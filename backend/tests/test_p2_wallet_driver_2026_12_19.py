"""P2 hardening (19 Dec 2026): bounded counter top-up reversal, payout
race lock, top-up input/self-credit guards, driver papers expiry gates.
Shared wallet stays license-gated OFF by default; tests enable it.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase, override_settings
from django.utils import timezone


def _tenant(slug, plan="growth"):
    from tenancy.models import Plan, Tenant
    plan_obj, _ = Plan.objects.get_or_create(code=plan); t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan_obj)
    t.auto_create_schema = False
    t.save()
    return t


def _customer(phone, **kw):
    from accounts.models import Customer
    return Customer.objects.create(phone=phone, phone_verified=True, **kw)


@override_settings(SHARED_WALLET_ENABLED=True)
class CounterTopupReversalTests(TransactionTestCase):
    def setUp(self):
        self.tenant = _tenant("p2rev")
        self.client_c = _customer("+212600000101")
        from accounts import shared_wallet as sw
        self.sw = sw
        sw.counter_topup(tenant_id=self.tenant.id, customer_id=self.client_c.id,
                         amount="100.00", idempotency_key="topup-1")

    def test_bounded_partial_reversal_and_idempotent_replay(self):
        tx, _ = self.sw.reverse_counter_topup(
            tenant_id=self.tenant.id, customer_id=self.client_c.id, amount="40.00",
            idempotency_key="rev-1", original_group_key="topup-1")
        self.client_c.refresh_from_db()
        self.assertEqual(self.client_c.wallet_balance, Decimal("60.00"))
        # Replay same key: no second debit.
        self.sw.reverse_counter_topup(
            tenant_id=self.tenant.id, customer_id=self.client_c.id, amount="40.00",
            idempotency_key="rev-1", original_group_key="topup-1")
        self.client_c.refresh_from_db()
        self.assertEqual(self.client_c.wallet_balance, Decimal("60.00"))
        self.assertTrue(self.sw.ledger_integrity()["balanced"])

    def test_reversal_cannot_exceed_original_or_other_tenant(self):
        from accounts.wallet_service import WalletError
        with self.assertRaises(WalletError):
            self.sw.reverse_counter_topup(
                tenant_id=self.tenant.id, customer_id=self.client_c.id,
                amount="100.01", idempotency_key="rev-x",
                original_group_key="topup-1")
        other = _tenant("p2rev2")
        with self.assertRaises(WalletError):
            self.sw.reverse_counter_topup(
                tenant_id=other.id, customer_id=self.client_c.id, amount="10.00",
                idempotency_key="rev-y", original_group_key="topup-1")
        with self.assertRaises(WalletError):
            self.sw.reverse_counter_topup(
                tenant_id=self.tenant.id, customer_id=self.client_c.id,
                amount="10.00", idempotency_key="rev-z",
                original_group_key="no-such-topup")

    def test_reversal_window_closes(self):
        from accounts.models import SharedWalletEntry
        from accounts.wallet_service import WalletError
        SharedWalletEntry.objects.filter(group_key="topup-1").update(
            created_at=timezone.now() - timedelta(hours=25))
        with self.assertRaises(WalletError):
            self.sw.reverse_counter_topup(
                tenant_id=self.tenant.id, customer_id=self.client_c.id,
                amount="10.00", idempotency_key="rev-old",
                original_group_key="topup-1")

    def test_invalid_amount_and_self_credit_refused(self):
        from accounts.models import TenantCustomerLink
        from accounts.wallet_service import WalletError
        with self.assertRaises(WalletError):
            self.sw.counter_topup(tenant_id=self.tenant.id,
                                  customer_id=self.client_c.id, amount="abc",
                                  idempotency_key="topup-bad")
        partner = _customer("+212600000102")
        from accounts.models import User
        admin = User.objects.create(username="p2admin")
        TenantCustomerLink.objects.create(tenant_id=self.tenant.id, customer=partner,
                                          linked_by_user_id=admin.id)
        with self.assertRaises(WalletError):
            self.sw.counter_topup(tenant_id=self.tenant.id,
                                  customer_id=partner.id, amount="50.00",
                                  idempotency_key="topup-self")


@override_settings(SHARED_WALLET_ENABLED=True)
class OwnerPayoutBoundTests(TransactionTestCase):
    def test_payout_never_exceeds_settlement(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError, credit_wallet, debit_wallet
        tenant = _tenant("p2pay")
        cust = _customer("+212600000103")
        credit_wallet(cust.id, Decimal("200.00"), idempotency_key="seed-1")
        # Wallet order payment leg: owner settlement +200.
        debit_wallet(cust.id, Decimal("200.00"), tx_type="payment",
                     idempotency_key="pay-1", tenant_id=tenant.id,
                     reference="order:P2TEST1")
        self.assertEqual(sw.owner_settlement_balance(tenant.id), Decimal("200.00"))
        sw.record_owner_payout(tenant_id=tenant.id, amount="150.00",
                               idempotency_key="payout-1")
        with self.assertRaises(WalletError):
            sw.record_owner_payout(tenant_id=tenant.id, amount="100.00",
                                   idempotency_key="payout-2")
        # Idempotent replay of payout-1 does not double-pay.
        sw.record_owner_payout(tenant_id=tenant.id, amount="150.00",
                               idempotency_key="payout-1")
        self.assertEqual(sw.owner_settlement_balance(tenant.id), Decimal("50.00"))


class DriverPapersExpiryTests(TransactionTestCase):
    def test_expired_papers_block_online_and_dispatch(self):
        from accounts.dispatch import pick_nearest_driver
        today = timezone.localdate()
        expired = _customer(
            "+212600000104", is_driver=True, driver_approved=True,
            driver_verification_status="approved", is_driver_online=True,
            driver_lat=35.78, driver_lng=-5.81,
            driver_position_updated_at=timezone.now(),
            driver_insurance_expiry=today - timedelta(days=1))
        fresh = _customer(
            "+212600000105", is_driver=True, driver_approved=True,
            driver_verification_status="approved", is_driver_online=True,
            driver_lat=35.781, driver_lng=-5.811,
            driver_position_updated_at=timezone.now(),
            driver_insurance_expiry=today + timedelta(days=30),
            driver_licence_expiry=today + timedelta(days=30))

        class Job:
            pickup_lat, pickup_lng = 35.78, -5.81
            dropoff_lat = dropoff_lng = None
            id = 999999
        picked = pick_nearest_driver(Job(), [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, fresh.id)
        self.assertNotEqual(picked.id, expired.id)
