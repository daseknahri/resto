"""Kepoli harden23 Track C: shared-wallet journal collision + future GPS.

Fresh 1 (wallet journal/idempotency): ``shared_wallet._post`` returned
whatever legs already existed under a group_key, with no kind / amount /
customer / tenant check. A counter top-up whose idempotency key collided
with an owner-payout group (owner/platform legs, no customer leg) credited
the client wallet and posted NO owner-settlement leg -- unbacked wallet
money, journal group still summing to zero so integrity read balanced.
A reversal replay under another tenant/customer likewise returned the
original tenant's entries as a false success.

Fresh 2 (dispatch GPS freshness): a driver position timestamped in the
future (clock drift/legacy row) satisfied every ``>= fresh_since`` check
forever -- ranked offers and pool accepts treated a fix from next year as
fresh indefinitely. Freshness now has an upper bound (small clock skew).
Wallet real money stays OFF in production; tests enable both flags.
"""
from datetime import timedelta
from decimal import Decimal

from django.test import TransactionTestCase, override_settings
from django.utils import timezone


def _tenant(slug, plan="growth"):
    from tenancy.models import Plan, Tenant

    plan_obj, _ = Plan.objects.get_or_create(code=plan)
    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan_obj)
    t.auto_create_schema = False
    t.save()
    return t


def _customer(phone, **kw):
    from accounts.models import Customer

    return Customer.objects.create(phone=phone, phone_verified=True, **kw)


@override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=True)
class SharedWalletGroupCollisionTests(TransactionTestCase):
    def test_topup_key_colliding_with_payout_group_mints_nothing(self):
        from accounts import shared_wallet as sw
        from accounts.models import SharedWalletEntry
        from accounts.wallet_service import WalletError, credit_wallet, debit_wallet

        tenant = _tenant("h23ccollide")
        cust = _customer("+212600023301")
        # Seed an owner settlement, then pay it out: journal group
        # "payout:pay-1" holds owner/platform legs only.
        credit_wallet(cust.id, Decimal("200.00"), idempotency_key="h23c-seed")
        debit_wallet(cust.id, Decimal("200.00"), tx_type="payment",
                     idempotency_key="h23c-pay", tenant_id=tenant.id,
                     reference="order:H23C1")
        sw.record_owner_payout(tenant_id=tenant.id, amount="150.00",
                               idempotency_key="pay-1")
        self.assertTrue(
            SharedWalletEntry.objects.filter(group_key="payout:pay-1").exists())
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))

        # Counter top-up reusing that group key must refuse, not credit
        # the wallet against the payout's legs.
        with self.assertRaises(WalletError):
            sw.counter_topup(tenant_id=tenant.id, customer_id=cust.id,
                             amount="100.00", idempotency_key="payout:pay-1")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("0.00"))
        self.assertTrue(sw.ledger_integrity()["balanced"])

    def test_reversal_replay_other_tenant_refused(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError

        tenant = _tenant("h23crev")
        other = _tenant("h23crev2")
        cust = _customer("+212600023302")
        sw.counter_topup(tenant_id=tenant.id, customer_id=cust.id,
                         amount="100.00", idempotency_key="h23c-topup")
        sw.reverse_counter_topup(
            tenant_id=tenant.id, customer_id=cust.id, amount="40.00",
            idempotency_key="h23c-rev", original_group_key="h23c-topup")
        # Same reversal key replayed by another tenant / amount is a
        # collision, never a false-success replay of tenant one's legs.
        with self.assertRaises(WalletError):
            sw.reverse_counter_topup(
                tenant_id=other.id, customer_id=cust.id, amount="40.00",
                idempotency_key="h23c-rev", original_group_key="h23c-topup")
        with self.assertRaises(WalletError):
            sw.reverse_counter_topup(
                tenant_id=tenant.id, customer_id=cust.id, amount="10.00",
                idempotency_key="h23c-rev", original_group_key="h23c-topup")
        cust.refresh_from_db()
        self.assertEqual(cust.wallet_balance, Decimal("60.00"))


class FutureGpsFreshnessTests(TransactionTestCase):
    def test_future_position_is_not_fresh_for_dispatch_pick(self):
        from accounts.dispatch import pick_nearest_driver

        today = timezone.localdate()
        driver = _customer(
            "+212600023303", is_driver=True, driver_approved=True,
            driver_verification_status="approved", is_driver_online=True,
            driver_lat=35.78, driver_lng=-5.81,
            driver_position_updated_at=timezone.now() + timedelta(days=365),
            driver_licence_expiry=today + timedelta(days=30),
            driver_insurance_expiry=today + timedelta(days=30))

        class Job:
            pickup_lat, pickup_lng = 35.78, -5.81
            dropoff_lat = dropoff_lng = None
            id = 999998
            tenant_id = None
            order_number = None
            expected_cash_due = Decimal("0")

        self.assertIsNone(pick_nearest_driver(Job(), []))
        # Control: the same driver with a genuinely fresh fix is picked.
        from accounts.models import Customer

        Customer.objects.filter(pk=driver.pk).update(
            driver_position_updated_at=timezone.now())
        picked = pick_nearest_driver(Job(), [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, driver.id)
