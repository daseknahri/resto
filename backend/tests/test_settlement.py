"""Settlement Phase 2 (option C, 8 Dec 2026) — cash hand-in, commission
collection, partner link, partner P2P.

Covers spec S1-S10 (S11 reconciler is a follow-up wave — the reconciler
extension in spec 6.1 is built here; S12 grep guards live in
test_platform_balance.CommissionGrepGuardTests):
  S1  cash top-up happy path (receipt + TOPUP + audit, platform untouched)
  S2  cash top-up idempotency (same key replays; different amount warns)
  S3  duplicate receipt_reference per tenant -> 409; other tenant allowed
  S4  guards (unverified / mismatch / no link / inactive / non-admin /
      missing reference / bad amounts / second-approval / non-MAD)
  S5  settle happy path (COMMISSION_DEBIT + SETTLEMENT + audit)
  S6  settle caps (wallet / accrued / zero)
  S7  settle idempotency (sequential + concurrent same-key)
  S8  combined cash-top-up-with-settle
  S9  settle reversal (incl. clamp + idempotency + re-settle)
  S10 partner P2P (flag on/off, partner/non-partner sender)

DB tests follow the _MoneyRailDBBase pattern (real tenant schema in
setUpClass, _fixture_teardown overridden). They skip without Postgres.
"""
import itertools
import threading
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from django_tenants.utils import schema_context
from rest_framework import status
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

import _dbprobe
from accounts.models import (
    Customer,
    PartnerCashReceipt,
    PlatformBalance,
    PlatformBalanceTransaction,
    TenantCustomerLink,
    User,
    WalletTransaction,
)
from accounts.views import CustomerWalletTransferView
from accounts.wallet_service import (
    capture_marketplace_commission,
    credit_wallet,
    record_cash_topup,
    reverse_marketplace_commission,
    reverse_partner_settlement,
    settle_partner_commission,
    unsettled_commission,
)
from sales.models import AdminAuditLog
from tenancy.models import Plan, Tenant

_DB_AVAILABLE = _dbprobe.db_available()

_phone_seq = itertools.count(601100010)
_receipt_seq = itertools.count(1)
_order_seq = itertools.count(1)


def _uphone():
    return "+212" + str(next(_phone_seq))


def _run_in_parallel(fn, n=2):
    """Run fn(i) in n threads that start together, each on its own DB
    connection (same helper shape as test_admin_wallet_bonus_readback)."""
    barrier = threading.Barrier(n)
    results = [None] * n
    errors = [None] * n

    def worker(i):
        try:
            barrier.wait(timeout=30)
            results[i] = fn(i)
        except Exception as exc:
            errors[i] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
    return results, errors


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class _SettlementDBBase(TransactionTestCase):
    SCHEMA = "settle_p2"
    PLAN_CODE = "settle-p2-plan"

    def _fixture_teardown(self):
        pass

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with connection.cursor() as cur:
            cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
        Tenant.objects.filter(schema_name__in=[cls.SCHEMA, "settle_p2_b", "settle_p2_c"]).delete()
        Plan.objects.filter(code=cls.PLAN_CODE).delete()
        cls._plan = Plan.objects.create(name="Settlement plan", code=cls.PLAN_CODE)
        tenant = Tenant(
            schema_name=cls.SCHEMA, name="Settlement Tenant",
            slug="settle-p2", plan=cls._plan,
        )
        tenant.auto_create_schema = False
        tenant.save()
        tenant.create_schema(check_if_exists=True, verbosity=0)
        cls.tenant_row = tenant
        # Second tenant row (inactive, no schema): inactive-tenant guard tests.
        tenant_b = Tenant(
            schema_name="settle_p2_b", name="Settlement Tenant B",
            slug="settle-p2-b", plan=cls._plan, is_active=False,
        )
        tenant_b.auto_create_schema = False
        tenant_b.save()
        cls.tenant_b_row = tenant_b
        # Third tenant row (active, no schema): cross-tenant receipt tests.
        tenant_c = Tenant(
            schema_name="settle_p2_c", name="Settlement Tenant C",
            slug="settle-p2-c", plan=cls._plan,
        )
        tenant_c.auto_create_schema = False
        tenant_c.save()
        cls.tenant_c_row = tenant_c

    @classmethod
    def tearDownClass(cls):
        try:
            with connection.cursor() as cur:
                cur.execute(f'DROP SCHEMA IF EXISTS "{cls.SCHEMA}" CASCADE')
            cls.tenant_row.delete()
            cls.tenant_b_row.delete()
            cls.tenant_c_row.delete()
            Plan.objects.filter(code=cls.PLAN_CODE).delete()
        finally:
            super().tearDownClass()

    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)
        # Raw SQL, NOT QuerySet.delete(): the ORM collector follows FKs into
        # tenant-app tables that do not exist in the public schema.
        with connection.cursor() as cur:
            cur.execute("DELETE FROM accounts_wallettransaction")
            cur.execute("DELETE FROM accounts_platformbalancetransaction")
            cur.execute("DELETE FROM accounts_platformbalance")
            cur.execute("DELETE FROM accounts_partnercashreceipt")
            cur.execute("DELETE FROM accounts_tenantcustomerlink")
            cur.execute("DELETE FROM sales_adminauditlog")
            cur.execute("DELETE FROM accounts_tenantfloattransaction")
            cur.execute("DELETE FROM accounts_customerorderref")
            cur.execute("DELETE FROM accounts_deliveryjob")
            cur.execute("DELETE FROM accounts_driverpayout")
            cur.execute("DELETE FROM accounts_customer")
            cur.execute("DELETE FROM accounts_user WHERE username = 'admin_settle'")
        Tenant.objects.filter(
            pk__in=[self.tenant_row.pk, self.tenant_b_row.pk, self.tenant_c_row.pk]
        ).update(float_balance=0)
        with schema_context(self.SCHEMA):
            from menu.models import Order

            Order.objects.all().delete()
        self.admin = User.objects.create_user(
            username="admin_settle",
            password="x",
            is_superuser=True,
            is_staff=True,
            role=User.Roles.PLATFORM_SUPERADMIN,
        )
        self.tenant = type(self).tenant_row
        self.tenant_b = type(self).tenant_b_row
        self.tenant_c = type(self).tenant_c_row
        self.client = APIClient(SERVER_NAME="localhost")
        self.client.force_authenticate(user=self.admin)

    # ── helpers ────────────────────────────────────────────────────────────
    def _customer(self, balance="0.00", verified=True, suspended=False):
        return Customer.objects.create(
            phone=_uphone(), phone_verified=verified,
            wallet_balance=Decimal(balance), is_suspended=suspended,
        )

    def _link(self, customer, tenant=None):
        return TenantCustomerLink.objects.create(
            tenant_id=(tenant or self.tenant).id,
            customer=customer,
            linked_by_user_id=self.admin.id,
        )

    def _accrue(self, amount="100.00", number=None):
        from menu.models import Order

        number = number or f"ORD-ST-{next(_order_seq):04d}"
        with schema_context(self.SCHEMA):
            order = Order.objects.create(
                order_number=number,
                source="marketplace",
                status="confirmed",
                fulfillment_type="pickup",
                payment_status=Order.PaymentStatus.UNPAID,
                customer_name="Settlement Diner",
                total=Decimal("100.00"),
                delivery_fee=Decimal("0.00"),
                commission_amount=Decimal(amount),
                commission_rate_applied=Decimal("0.10"),
                currency="MAD",
            )
            return capture_marketplace_commission(order, tenant_id=self.tenant.id)

    def _fund(self, customer, amount):
        return credit_wallet(
            customer.id, amount,
            idempotency_key=f"settle-seed-{customer.id}-{amount}-{next(_receipt_seq)}",
        )

    def _receipt_ref(self):
        return f"CASH-2026-12-08-{next(_receipt_seq):03d}"

    def _cash_body(self, **over):
        body = {
            "tenant_id": self.tenant.id,
            "amount": "100.00",
            "receipt_reference": self._receipt_ref(),
            "received_at": "2026-12-08T10:00:00Z",
            "note": "Cash at the office",
        }
        body.update(over)
        return body

    def _settle_body(self, **over):
        body = {"tenant_id": self.tenant.id, "reference": "STL-1"}
        body.update(over)
        return body

    def _post_cash(self, body):
        return self.client.post("/api/admin/wallet/cash-topup/", body, format="json")

    def _post_settle(self, body):
        return self.client.post("/api/admin/wallet/settle-commission/", body, format="json")

    def _post_link(self, tenant_id, body):
        return self.client.post(
            f"/api/admin/tenants/{tenant_id}/link-customer/", body, format="json"
        )

    def _post_unlink(self, tenant_id):
        return self.client.post(
            f"/api/admin/tenants/{tenant_id}/unlink-customer/", {}, format="json"
        )

    def _get_link(self, tenant_id):
        return self.client.get(f"/api/admin/tenants/{tenant_id}/link-customer/")

    def _wallet(self, customer):
        customer.refresh_from_db()
        return customer.wallet_balance

    def _platform(self):
        row = PlatformBalance.objects.filter(pk=1).first()
        return Decimal("0.00") if row is None else row.balance

    def _audit_count(self, action):
        return AdminAuditLog.objects.filter(action=action).count()


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestPartnerLink(_SettlementDBBase):
    def test_link_happy_path_creates_link_and_audit(self):
        cust = self._customer()
        r = self._post_link(self.tenant.id, {"customer_id": cust.id, "note": "owner"})
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data["tenant_id"], self.tenant.id)
        self.assertEqual(r.data["customer_id"], cust.id)
        link = TenantCustomerLink.objects.get()
        self.assertEqual(link.customer_id, cust.id)
        self.assertIsNone(link.unlinked_at)
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.TENANT_CUSTOMER_LINKED), 1
        )

    def test_get_link_reports_state(self):
        r = self._get_link(self.tenant.id)
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertFalse(r.data["linked"])
        cust = self._customer()
        self._link(cust)
        r = self._get_link(self.tenant.id)
        self.assertTrue(r.data["linked"])
        self.assertEqual(r.data["customer_id"], cust.id)

    def test_second_link_conflicts_until_unlink(self):
        c1 = self._customer()
        c2 = self._customer()
        self.assertEqual(
            self._post_link(self.tenant.id, {"customer_id": c1.id}).status_code,
            status.HTTP_201_CREATED,
        )
        r = self._post_link(self.tenant.id, {"customer_id": c2.id})
        self.assertEqual(r.status_code, status.HTTP_409_CONFLICT, r.data)
        self.assertEqual(TenantCustomerLink.objects.count(), 1)

    def test_unlink_then_relink(self):
        c1 = self._customer()
        c2 = self._customer()
        self._link(c1)
        r = self._post_unlink(self.tenant.id)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["customer_id"], c1.id)
        link = TenantCustomerLink.objects.get(customer_id=c1.id)
        self.assertIsNotNone(link.unlinked_at)
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.TENANT_CUSTOMER_UNLINKED), 1
        )
        r = self._post_link(self.tenant.id, {"customer_id": c2.id})
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(TenantCustomerLink.objects.filter(unlinked_at__isnull=True).count(), 1)

    def test_link_missing_customer_404(self):
        r = self._post_link(self.tenant.id, {"customer_id": 999999})
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

    def test_link_suspended_customer_403(self):
        cust = self._customer(suspended=True)
        r = self._post_link(self.tenant.id, {"customer_id": cust.id})
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN)

    def test_link_requires_admin(self):
        cust = self._customer()
        plain = User.objects.create_user(
            username="plain_settle",
            password="x",
            role=User.Roles.TENANT_OWNER,
            tenant=self.tenant,
        )
        other = APIClient(SERVER_NAME="localhost")
        other.force_authenticate(user=plain)
        r = other.post(
            f"/api/admin/tenants/{self.tenant.id}/link-customer/",
            {"customer_id": cust.id},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN)

    def test_unlink_without_link_404(self):
        r = self._post_unlink(self.tenant.id)
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

    def test_link_missing_tenant_404(self):
        cust = self._customer()
        r = self._post_link(999999, {"customer_id": cust.id})
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestCashTopup(_SettlementDBBase):
    def test_happy_path(self):
        cust = self._customer()
        self._link(cust)
        r = self._post_cash(self._cash_body(amount="150.00"))
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertFalse(r.data.get("duplicate"))
        self.assertEqual(r.data["new_balance"], "150.00")
        self.assertEqual(r.data["settled_amount"], "0.00")
        self.assertEqual(r.data["remaining_receivable"], "0.00")
        self.assertEqual(r.data["topped_up"], "150.00")
        self.assertEqual(r.data["left_in_wallet"], "150.00")
        receipt = PartnerCashReceipt.objects.get()
        self.assertEqual(receipt.amount, Decimal("150.00"))
        self.assertEqual(receipt.customer_id, cust.id)
        self.assertEqual(receipt.tenant_id, self.tenant.id)
        self.assertIsNotNone(receipt.wallet_transaction_id)
        self.assertEqual(self._wallet(cust), Decimal("150.00"))
        # Cash in never touches the platform balance.
        self.assertEqual(self._platform(), Decimal("0.00"))
        tx = WalletTransaction.objects.get(customer=cust)
        self.assertEqual(tx.type, WalletTransaction.Type.TOPUP)
        self.assertTrue(tx.reference.startswith("cash:"))
        self.assertEqual(tx.balance_after, Decimal("150.00"))
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.PARTNER_CASH_TOPUP), 1
        )

    def test_replay_same_key_moves_money_once(self):
        cust = self._customer()
        self._link(cust)
        body = self._cash_body(amount="100.00", idempotency_key="k-replay-1")
        r1 = self._post_cash(body)
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        self.assertFalse(r1.data.get("duplicate"))
        r2 = self._post_cash(body)
        self.assertEqual(r2.status_code, status.HTTP_200_OK, r2.data)
        self.assertTrue(r2.data.get("duplicate"))
        self.assertEqual(r2.data["new_balance"], "100.00")
        self.assertEqual(PartnerCashReceipt.objects.count(), 1)
        self.assertEqual(
            WalletTransaction.objects.filter(
                customer=cust, type=WalletTransaction.Type.TOPUP
            ).count(),
            1,
        )
        self.assertEqual(self._wallet(cust), Decimal("100.00"))

    def test_replay_different_amount_returns_original(self):
        cust = self._customer()
        self._link(cust)
        r1 = self._post_cash(
            self._cash_body(amount="100.00", idempotency_key="k-replay-2")
        )
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        r2 = self._post_cash(
            self._cash_body(amount="150.00", idempotency_key="k-replay-2")
        )
        self.assertEqual(r2.status_code, status.HTTP_200_OK, r2.data)
        self.assertTrue(r2.data.get("duplicate"))
        self.assertEqual(PartnerCashReceipt.objects.count(), 1)
        self.assertEqual(PartnerCashReceipt.objects.get().amount, Decimal("100.00"))
        self.assertEqual(self._wallet(cust), Decimal("100.00"))

    def test_duplicate_reference_same_tenant_409(self):
        cust = self._customer()
        self._link(cust)
        ref = self._receipt_ref()
        r1 = self._post_cash(self._cash_body(amount="100.00", receipt_reference=ref))
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        r2 = self._post_cash(
            self._cash_body(amount="50.00", receipt_reference=ref, idempotency_key="k-dup-ref")
        )
        self.assertEqual(r2.status_code, status.HTTP_409_CONFLICT, r2.data)
        self.assertEqual(PartnerCashReceipt.objects.count(), 1)
        self.assertEqual(self._wallet(cust), Decimal("100.00"))

    def test_same_reference_other_tenant_allowed(self):
        cust = self._customer()
        self._link(cust)
        cust_c = self._customer()
        self._link(cust_c, tenant=self.tenant_c)
        ref = self._receipt_ref()
        r1 = self._post_cash(self._cash_body(amount="100.00", receipt_reference=ref))
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        r2 = self._post_cash(
            self._cash_body(
                tenant_id=self.tenant_c.id,
                amount="50.00",
                receipt_reference=ref,
                idempotency_key="k-x-tenant",
            )
        )
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED, r2.data)
        self.assertEqual(PartnerCashReceipt.objects.count(), 2)

    def test_unverified_partner_400(self):
        cust = self._customer(verified=False)
        self._link(cust)
        r = self._post_cash(self._cash_body())
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)
        self.assertEqual(PartnerCashReceipt.objects.count(), 0)

    def test_customer_mismatch_400(self):
        cust = self._customer()
        other = self._customer()
        self._link(cust)
        r = self._post_cash(self._cash_body(customer_id=other.id))
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)
        self.assertEqual(self._wallet(other), Decimal("0.00"))

    def test_no_link_400(self):
        self._customer()
        r = self._post_cash(self._cash_body())
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)

    def test_inactive_tenant_400(self):
        cust = self._customer()
        self._link(cust, tenant=self.tenant_b)
        r = self._post_cash(self._cash_body(tenant_id=self.tenant_b.id))
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)
        self.assertEqual(PartnerCashReceipt.objects.count(), 0)

    def test_non_admin_403(self):
        cust = self._customer()
        self._link(cust)
        plain = User.objects.create_user(
            username="plain_settle2",
            password="x",
            role=User.Roles.TENANT_OWNER,
            tenant=self.tenant,
        )
        other = APIClient(SERVER_NAME="localhost")
        other.force_authenticate(user=plain)
        r = other.post("/api/admin/wallet/cash-topup/", self._cash_body(), format="json")
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN)

    def test_missing_reference_400(self):
        cust = self._customer()
        self._link(cust)
        body = self._cash_body()
        del body["receipt_reference"]
        r = self._post_cash(body)
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)

    def test_bad_amounts_400(self):
        cust = self._customer()
        self._link(cust)
        for bad in ("0.00", "-5.00", "100000.01", "not-a-number"):
            r = self._post_cash(self._cash_body(amount=bad))
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, (bad, r.data))
        self.assertEqual(PartnerCashReceipt.objects.count(), 0)

    def test_second_approval_threshold(self):
        cust = self._customer()
        self._link(cust)
        r = self._post_cash(self._cash_body(amount="50000.01"))
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)
        self.assertEqual(r.data.get("code"), "requires_second_approval")
        self.assertEqual(PartnerCashReceipt.objects.count(), 0)
        self.assertEqual(self._wallet(cust), Decimal("0.00"))
        # Exactly at the threshold is allowed.
        r = self._post_cash(self._cash_body(amount="50000.00"))
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)

    def test_non_mad_400(self):
        cust = self._customer()
        self._link(cust)
        r = self._post_cash(self._cash_body(currency="EUR"))
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)

    def test_missing_received_at_400(self):
        cust = self._customer()
        self._link(cust)
        body = self._cash_body()
        del body["received_at"]
        r = self._post_cash(body)
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST, r.data)

    def test_missing_tenant_404(self):
        r = self._post_cash(self._cash_body(tenant_id=999999))
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND)

@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSettleCommission(_SettlementDBBase):
    def _setup(self, accrued="100.00", wallet="150.00"):
        cust = self._customer(balance=wallet)
        self._link(cust)
        self._accrue(accrued)
        return cust

    def test_happy_path_settle_all(self):
        cust = self._setup()
        r = self._post_settle(self._settle_body(reference="STL-1", idempotency_key="s-all-1"))
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["settled_amount"], "100.00")
        self.assertEqual(r.data["remaining_receivable"], "0.00")
        self.assertEqual(r.data["wallet_balance_after"], "50.00")
        self.assertIsNotNone(r.data["platform_tx_id"])
        self.assertIsNotNone(r.data["wallet_tx_id"])
        self.assertFalse(r.data["duplicate"])
        self.assertEqual(self._wallet(cust), Decimal("50.00"))
        self.assertEqual(self._platform(), Decimal("0.00"))
        tx = PlatformBalanceTransaction.objects.get(type=PlatformBalanceTransaction.Type.SETTLEMENT)
        self.assertEqual(tx.amount, Decimal("100.00"))
        self.assertEqual(tx.balance_after, Decimal("0.00"))
        self.assertEqual(tx.tenant_id, self.tenant.id)
        wtx = WalletTransaction.objects.get(customer=cust, type=WalletTransaction.Type.COMMISSION_DEBIT)
        self.assertEqual(wtx.amount, Decimal("100.00"))
        self.assertEqual(wtx.balance_after, Decimal("50.00"))
        self.assertTrue(wtx.reference.startswith("settlement:"))
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.COMMISSION_SETTLED), 1
        )
        self.assertEqual(unsettled_commission(self.tenant.id), Decimal("0.00"))

    def test_wallet_smaller_than_accrued_settles_wallet(self):
        cust = self._setup(wallet="40.00")
        r = self._post_settle(self._settle_body(reference="STL-2", idempotency_key="s-wallet-1"))
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["settled_amount"], "40.00")
        self.assertEqual(r.data["remaining_receivable"], "60.00")
        self.assertEqual(r.data["wallet_balance_after"], "0.00")
        self.assertEqual(self._platform(), Decimal("60.00"))

    def test_zero_accrued_is_noop(self):
        cust = self._setup(accrued="0.00", wallet="50.00")
        # Accrue 0 creates no capture; settle-all is a no-op.
        r = self._post_settle(self._settle_body(reference="STL-3", idempotency_key="s-zero-1"))
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["settled_amount"], "0.00")
        self.assertIsNone(r.data["platform_tx_id"])
        self.assertIsNone(r.data["wallet_tx_id"])
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            0,
        )
        self.assertEqual(
            WalletTransaction.objects.filter(
                customer=cust, type=WalletTransaction.Type.COMMISSION_DEBIT
            ).count(),
            0,
        )
        self.assertEqual(self._wallet(cust), Decimal("50.00"))

    def test_explicit_amount_above_wallet_402(self):
        cust = self._setup()
        r = self._post_settle(
            self._settle_body(amount="200.00", reference="STL-4", idempotency_key="s-402-1")
        )
        self.assertEqual(r.status_code, status.HTTP_402_PAYMENT_REQUIRED, r.data)
        self.assertEqual(self._wallet(cust), Decimal("150.00"))
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            0,
        )

    def test_explicit_amount_above_accrued_clamps(self):
        cust = self._setup()
        # 120 is above accrued (100) but inside the wallet (150), so the
        # accrued clamp — not the 402 wallet check — is exercised.
        r = self._post_settle(
            self._settle_body(amount="120.00", reference="STL-5", idempotency_key="s-clamp-1")
        )
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["settled_amount"], "100.00")
        self.assertEqual(r.data["remaining_receivable"], "0.00")

    def test_second_settle_after_full_settle_noop(self):
        cust = self._setup()
        self._post_settle(self._settle_body(reference="STL-6", idempotency_key="s-6a"))
        r = self._post_settle(
            self._settle_body(reference="STL-7", idempotency_key="s-6b")
        )
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data["settled_amount"], "0.00")
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            1,
        )

    def test_same_key_replay_moves_money_once(self):
        cust = self._setup()
        body = self._settle_body(reference="STL-8", idempotency_key="s-replay-1")
        r1 = self._post_settle(body)
        self.assertEqual(r1.status_code, status.HTTP_200_OK, r1.data)
        self.assertFalse(r1.data["duplicate"])
        r2 = self._post_settle(body)
        self.assertEqual(r2.status_code, status.HTTP_200_OK, r2.data)
        self.assertTrue(r2.data["duplicate"])
        self.assertEqual(r2.data["settled_amount"], "100.00")
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            1,
        )
        self.assertEqual(self._wallet(cust), Decimal("50.00"))

    def test_concurrent_same_key_settles_once(self):
        cust = self._setup()
        admin_id = self.admin.id
        tenant_id = self.tenant.id
        cust_id = cust.id
        results, errors = _run_in_parallel(
            lambda i: settle_partner_commission(
                admin_id, tenant_id, customer_id=cust_id,
                idempotency_key="s-conc-1", reference="STL-CONC",
            ),
            n=5,
        )
        self.assertEqual(errors, [None] * 5, errors)
        settled_rows = PlatformBalanceTransaction.objects.filter(
            type=PlatformBalanceTransaction.Type.SETTLEMENT
        )
        self.assertEqual(settled_rows.count(), 1)
        self.assertEqual(settled_rows.get().amount, Decimal("100.00"))
        self.assertEqual(self._wallet(cust), Decimal("50.00"))
        self.assertEqual(self._platform(), Decimal("0.00"))
        self.assertEqual(
            sum(1 for _, _, dup in results if not dup), 1,
            "exactly one thread should win the settle",
        )


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestCombinedCashTopupSettle(_SettlementDBBase):
    def test_settle_up_to_settles_from_new_cash(self):
        cust = self._customer()
        self._link(cust)
        self._accrue("100.00")
        r = self._post_cash(
            self._cash_body(amount="100.00", settle_up_to="100.00")
        )
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data["settled_amount"], "100.00")
        self.assertEqual(r.data["remaining_receivable"], "0.00")
        self.assertEqual(r.data["new_balance"], "0.00")
        self.assertEqual(r.data["topped_up"], "100.00")
        self.assertEqual(r.data["left_in_wallet"], "0.00")
        self.assertEqual(self._wallet(cust), Decimal("0.00"))
        self.assertEqual(self._platform(), Decimal("0.00"))
        receipt = PartnerCashReceipt.objects.get()
        self.assertEqual(receipt.settled_amount, Decimal("100.00"))
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            1,
        )
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.PARTNER_CASH_TOPUP), 1
        )
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.COMMISSION_SETTLED), 1
        )

    def test_settle_up_to_partial(self):
        cust = self._customer()
        self._link(cust)
        self._accrue("100.00")
        r = self._post_cash(
            self._cash_body(amount="200.00", settle_up_to="60.00")
        )
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data["settled_amount"], "60.00")
        self.assertEqual(r.data["remaining_receivable"], "40.00")
        self.assertEqual(r.data["new_balance"], "140.00")
        self.assertEqual(r.data["left_in_wallet"], "140.00")

    def test_settle_up_to_zero_is_topup_only(self):
        cust = self._customer()
        self._link(cust)
        self._accrue("100.00")
        r = self._post_cash(
            self._cash_body(amount="100.00", settle_up_to="0.00")
        )
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data["settled_amount"], "0.00")
        self.assertEqual(r.data["new_balance"], "100.00")
        self.assertEqual(self._platform(), Decimal("100.00"))
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            0,
        )

    def test_combined_replay_returns_truthful_figures(self):
        cust = self._customer()
        self._link(cust)
        self._accrue("100.00")
        body = self._cash_body(
            amount="100.00", settle_up_to="100.00", idempotency_key="k-combo-1"
        )
        r1 = self._post_cash(body)
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        r2 = self._post_cash(body)
        self.assertEqual(r2.status_code, status.HTTP_200_OK, r2.data)
        self.assertTrue(r2.data["duplicate"])
        self.assertEqual(r2.data["settled_amount"], "100.00")
        self.assertEqual(r2.data["remaining_receivable"], "0.00")
        self.assertEqual(r2.data["new_balance"], "0.00")
        self.assertEqual(PartnerCashReceipt.objects.count(), 1)
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.SETTLEMENT
            ).count(),
            1,
        )
        self.assertEqual(self._wallet(cust), Decimal("0.00"))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestSettleReversal(_SettlementDBBase):
    def _settled(self, accrued="100.00", wallet="150.00", settle="60.00"):
        cust = self._customer(balance=wallet)
        self._link(cust)
        self._accrue(accrued)
        settle_partner_commission(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal(settle), idempotency_key="rev-setup-1", reference="SETUP-1",
        )
        return cust

    def test_reverse_happy_path(self):
        cust = self._settled()
        self.assertEqual(self._wallet(cust), Decimal("90.00"))
        self.assertEqual(self._platform(), Decimal("40.00"))
        ptx, wtx, dup = reverse_partner_settlement(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal("60.00"), idempotency_key="rev-1", reference="REV-1",
        )
        self.assertFalse(dup)
        self.assertIsNotNone(ptx)
        self.assertIsNotNone(wtx)
        self.assertEqual(self._wallet(cust), Decimal("150.00"))
        self.assertEqual(self._platform(), Decimal("100.00"))
        rev = PlatformBalanceTransaction.objects.get(
            type=PlatformBalanceTransaction.Type.REVERSAL,
            reference="settlement-rev:REV-1",
        )
        self.assertEqual(rev.amount, Decimal("60.00"))
        self.assertEqual(rev.balance_after, Decimal("100.00"))
        self.assertEqual(
            WalletTransaction.objects.get(
                customer=cust, type=WalletTransaction.Type.COMMISSION_REVERSAL
            ).amount,
            Decimal("60.00"),
        )
        self.assertEqual(
            self._audit_count(AdminAuditLog.Actions.COMMISSION_SETTLEMENT_REVERSED), 1
        )
        self.assertEqual(unsettled_commission(self.tenant.id), Decimal("100.00"))

    def test_reverse_same_key_idempotent(self):
        cust = self._settled()
        kw = dict(
            platform_actor_user_id=self.admin.id, tenant_id=self.tenant.id,
            customer_id=cust.id, amount=Decimal("60.00"),
            idempotency_key="rev-2", reference="REV-2",
        )
        reverse_partner_settlement(**kw)
        ptx, wtx, dup = reverse_partner_settlement(**kw)
        self.assertTrue(dup)
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.REVERSAL
            ).count(),
            1,
        )
        self.assertEqual(self._wallet(cust), Decimal("150.00"))

    def test_reverse_more_than_settled_clamps(self):
        cust = self._settled()
        ptx, wtx, dup = reverse_partner_settlement(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal("100.00"), idempotency_key="rev-3", reference="REV-3",
        )
        self.assertFalse(dup)
        self.assertEqual(self._wallet(cust), Decimal("150.00"))
        self.assertEqual(self._platform(), Decimal("100.00"))

    def test_reverse_nothing_settled_noop(self):
        cust = self._customer()
        self._link(cust)
        ptx, wtx, dup = reverse_partner_settlement(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal("10.00"), idempotency_key="rev-4", reference="REV-4",
        )
        self.assertIsNone(ptx)
        self.assertIsNone(wtx)
        self.assertFalse(dup)
        self.assertEqual(
            PlatformBalanceTransaction.objects.filter(
                type=PlatformBalanceTransaction.Type.REVERSAL
            ).count(),
            0,
        )

    def test_reversed_amount_is_settleable_again(self):
        # Pins the corrected unsettled formula: a settlement reversal puts
        # the amount back into the receivable, so it can be settled again.
        cust = self._settled()
        reverse_partner_settlement(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal("60.00"), idempotency_key="rev-5", reference="REV-5",
        )
        ptx, wtx, dup = settle_partner_commission(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            amount=Decimal("60.00"), idempotency_key="re-settle-1", reference="STL-RE",
        )
        self.assertFalse(dup)
        self.assertIsNotNone(ptx)
        self.assertEqual(self._wallet(cust), Decimal("90.00"))
        self.assertEqual(self._platform(), Decimal("40.00"))
        self.assertEqual(unsettled_commission(self.tenant.id), Decimal("40.00"))


@pytest.mark.skipif(not _DB_AVAILABLE, reason="Postgres not available locally")
class TestPartnerP2P(_SettlementDBBase):
    def setUp(self):
        super().setUp()
        self.factory = APIRequestFactory()
        self.view = CustomerWalletTransferView.as_view()

    def _p2p(self, sender, recipient_phone, amount="10.00"):
        req = self.factory.post(
            "/api/customer/wallet/transfer/",
            {"recipient_phone": recipient_phone, "amount": amount},
            format="json",
        )
        req.session = {"customer_id": sender.id}
        force_authenticate(req, user=sender)
        return self.view(req)

    @override_settings(WALLET_P2P_ENABLED=False, WALLET_PARTNER_P2P_ENABLED=False)
    def test_flags_off_403(self):
        sender = self._customer(balance="50.00")
        self._link(sender)
        recipient = self._customer()
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN, r.data)

    @override_settings(WALLET_P2P_ENABLED=False, WALLET_PARTNER_P2P_ENABLED=True)
    def test_partner_flag_on_non_partner_sender_403(self):
        sender = self._customer(balance="50.00")
        recipient = self._customer()
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN, r.data)

    @override_settings(WALLET_P2P_ENABLED=False, WALLET_PARTNER_P2P_ENABLED=True)
    def test_partner_flag_on_partner_sender_moves_money(self):
        sender = self._customer(balance="50.00")
        self._link(sender)
        recipient = self._customer()
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(self._wallet(sender), Decimal("40.00"))
        self.assertEqual(self._wallet(recipient), Decimal("10.00"))

    @override_settings(WALLET_P2P_ENABLED=False, WALLET_PARTNER_P2P_ENABLED=True)
    def test_partner_sender_unverified_recipient_404(self):
        sender = self._customer(balance="50.00")
        self._link(sender)
        recipient = self._customer(verified=False)
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_404_NOT_FOUND, r.data)

    @override_settings(WALLET_P2P_ENABLED=True, WALLET_PARTNER_P2P_ENABLED=False)
    def test_consumer_flag_still_works_for_non_partner(self):
        sender = self._customer(balance="50.00")
        recipient = self._customer()
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(self._wallet(sender), Decimal("40.00"))

    @override_settings(WALLET_P2P_ENABLED=False, WALLET_PARTNER_P2P_ENABLED=False)
    def test_partner_flag_off_partner_sender_403(self):
        sender = self._customer(balance="50.00")
        self._link(sender)
        recipient = self._customer()
        r = self._p2p(sender, recipient.phone)
        self.assertEqual(r.status_code, status.HTTP_403_FORBIDDEN, r.data)


class ReconcileSettlementExtensionTests(_SettlementDBBase):
    """R13-G3 (M-1/M-4): reconciler extension — checks 8 SETTLED, 9 CASH-BACKED,
    10 UNSETTLED-AGED, 11 NEGATIVE-BALANCE (settlement spec §6.1, S11). All
    report-only: the run completes and the ledger is untouched."""

    def _run_reconcile(self, *args):
        out = StringIO()
        call_command("reconcile_platform_balance", *args, stdout=out, stderr=out)
        return out.getvalue()

    def _settle_all(self, accrued="100.00", wallet="150.00"):
        cust = self._customer(balance=wallet)
        self._link(cust)
        self._accrue(accrued)
        settle_partner_commission(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            idempotency_key=f"r13g3-settle-{next(_receipt_seq)}",
            reference="STL-R13G3",
        )
        return cust

    def _cash_topup(self, amount="100.00"):
        cust = self._customer(balance="0.00")
        self._link(cust)
        result = record_cash_topup(
            admin_user_id=self.admin.id, tenant_id=self.tenant.id,
            customer_id=cust.id, amount=Decimal(amount),
            receipt_reference=self._receipt_ref(), received_at=timezone.now(),
            idempotency_key=f"r13g3-cash-{next(_receipt_seq)}",
        )
        return cust, result

    # ── check 8: SETTLED ────────────────────────────────────────────────
    def test_settled_match_is_clean(self):
        self._settle_all()
        out = self._run_reconcile()
        self.assertIn("settled_drift=0", out)
        self.assertNotIn("SETTLED-DRIFT", out)

    def test_settled_drift_is_reported(self):
        cust = self._settle_all()
        WalletTransaction.objects.filter(
            customer=cust, type=WalletTransaction.Type.COMMISSION_DEBIT,
        ).update(amount=Decimal("50.00"))
        out = self._run_reconcile()
        self.assertIn("SETTLED-DRIFT", out)
        self.assertIn("settled_drift=1", out)

    def test_settled_drift_is_report_only(self):
        cust = self._settle_all()
        WalletTransaction.objects.filter(
            customer=cust, type=WalletTransaction.Type.COMMISSION_DEBIT,
        ).update(amount=Decimal("50.00"))
        before = list(WalletTransaction.objects.values("id", "amount"))
        out = self._run_reconcile("--fix")
        self.assertIn("SETTLED-DRIFT", out)
        self.assertEqual(list(WalletTransaction.objects.values("id", "amount")), before)

    # ── check 9: CASH-BACKED ────────────────────────────────────────────
    def test_cash_backed_match_is_clean(self):
        self._cash_topup()
        out = self._run_reconcile()
        self.assertIn("cash_backed[receipt_orphans=0 wallet_orphans=0 mismatch=0]", out)
        self.assertNotIn("CASH-", out)

    def test_cash_backed_orphan_receipt(self):
        PartnerCashReceipt.objects.create(
            tenant_id=self.tenant.id, customer_id=self._customer().id,
            amount=Decimal("25.00"), receipt_reference=self._receipt_ref(),
            received_by_user_id=self.admin.id, received_at=timezone.now(),
            wallet_transaction_id=None,
            idempotency_key=f"r13g3-orphan-rcpt-{next(_receipt_seq)}",
        )
        out = self._run_reconcile()
        self.assertIn("CASH-ORPHAN-RECEIPT", out)
        self.assertIn("cash_backed[receipt_orphans=1", out)

    def test_cash_backed_orphan_wallet(self):
        cust = self._customer(balance="0.00")
        credit_wallet(
            cust.id, Decimal("40.00"),
            tx_type=WalletTransaction.Type.TOPUP,
            idempotency_key=f"r13g3-orphan-wtx-{next(_receipt_seq)}",
            reference="cash:ORPHAN-NO-RECEIPT",
        )
        out = self._run_reconcile()
        self.assertIn("CASH-ORPHAN-WALLET", out)
        self.assertIn("cash_backed[receipt_orphans=0 wallet_orphans=1", out)

    def test_cash_backed_amount_mismatch(self):
        _cust, result = self._cash_topup()
        PartnerCashReceipt.objects.filter(pk=result["receipt"].id).update(
            amount=Decimal("90.00")
        )
        out = self._run_reconcile()
        self.assertIn("CASH-AMOUNT-MISMATCH", out)
        self.assertIn("cash_backed[receipt_orphans=0 wallet_orphans=0 mismatch=1]", out)

    def test_cash_backed_key_mismatch(self):
        _cust, result = self._cash_topup()
        PartnerCashReceipt.objects.filter(pk=result["receipt"].id).update(
            idempotency_key=f"r13g3-other-key-{next(_receipt_seq)}"
        )
        out = self._run_reconcile()
        self.assertIn("CASH-KEY-MISMATCH", out)
        self.assertIn("cash_backed[receipt_orphans=0 wallet_orphans=0 mismatch=1]", out)

    # ── check 10: UNSETTLED-AGED ────────────────────────────────────────
    def test_unsettled_aged_old_capture_is_flagged(self):
        self._accrue("100.00")
        PlatformBalanceTransaction.objects.filter(
            type=PlatformBalanceTransaction.Type.CAPTURE,
        ).update(created_at=timezone.now() - timedelta(days=10))
        out = self._run_reconcile()
        self.assertIn("UNSETTLED-AGED", out)
        self.assertIn("unsettled_aged=1", out)

    def test_unsettled_aged_recent_capture_is_clean(self):
        self._accrue("100.00")
        out = self._run_reconcile()
        self.assertIn("unsettled_aged=0", out)
        self.assertNotIn("UNSETTLED-AGED", out)

    # ── check 11: NEGATIVE-BALANCE (cancel-after-settle, R14 follow-up) ──
    def test_negative_balance_cancel_after_settle_is_flagged(self):
        cust = self._customer(balance="150.00")
        self._link(cust)
        number = f"ORD-ST-{next(_order_seq):04d}"
        self._accrue("100.00", number=number)
        settle_partner_commission(
            self.admin.id, self.tenant.id, customer_id=cust.id,
            idempotency_key=f"r13g3-settle-neg-{next(_receipt_seq)}",
            reference="STL-R13G3-NEG",
        )
        self.assertEqual(self._platform(), Decimal("0.00"))
        with schema_context(self.SCHEMA):
            from menu.models import Order

            order = Order.objects.get(order_number=number)
            reverse_marketplace_commission(
                order, tenant_id=self.tenant.id, amount=Decimal("100.00"),
                reason="cancel", reference_suffix="cancel",
            )
        # The reversal clamps to captured-minus-reversed (100.00), not to the
        # platform balance — the balance goes to -100.00. The reconciler must
        # surface it; the service fix (reverse the settlement leg first) is
        # the R14 follow-up, not this wave.
        self.assertEqual(self._platform(), Decimal("-100.00"))
        out = self._run_reconcile()
        self.assertIn("NEGATIVE-BALANCE", out)
        self.assertIn("negative=1", out)

    # ── schemaless tenants: order checks skip, run completes ──────────
    def test_schemaless_tenant_rows_do_not_crash_reconciler(self):
        """R13-G3: the base fixture deliberately carries two tenant rows with
        no Postgres schema (settle_p2_b inactive, settle_p2_c active). The
        order checks (2, 3, 4, 6) enter each tenant's schema to read
        menu_order — a tenant-app table with no public fallback — so a
        schemaless row used to crash the whole run with UndefinedTable
        before any check reported. The run must complete and print one
        SKIPPED-TENANT-NO-SCHEMA line per schemaless tenant; the public-table
        checks still see every tenant."""
        out = self._run_reconcile()
        self.assertIn("reconcile_platform_balance:", out)
        for schema in ("settle_p2_b", "settle_p2_c"):
            self.assertIn("SKIPPED-TENANT-NO-SCHEMA", out)
            self.assertIn(f"schema={schema}", out)
            self.assertEqual(out.count(f"schema={schema}"), 1)
