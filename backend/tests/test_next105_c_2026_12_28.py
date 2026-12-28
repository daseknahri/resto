"""Kepoli next105 Track C: driver/payout/P1.

Residuals (next104 C) verified on base: payout replay leg
identity (next102/next104 C) checked driver/type/amount/
currency/reference/note/vertical but not tenant_id or
balance_after -- a leg relabelled to a restaurant tenant, or
with its balance snapshot nulled/negated, still replayed as
the exact single-ledger debit. The leg is created exact
(tenant_id None, balance_after the post-debit balance, never
null/negative); replay now requires that identity, refusal
never moves money again. Replay (incl. deleted-leg
completion) also ran before the driver-row lock; it now runs
under the same lock as a fresh settlement. Deleted-leg
completion and settle clamp pins stay. Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600105010)
_ordn_seq = itertools.count(1)


class Next105CPayoutReplayLegIdentityTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N105-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_replay_with_tenant_or_balance_tampered_leg_refused(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, WalletTransaction
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n105c-key1")
        leg = WalletTransaction.objects.get(
            idempotency_key=f"driverpayout:{payout.id}")
        # Created exact identity, pinned.
        self.assertIsNone(leg.tenant_id)
        self.assertEqual(leg.balance_after, Decimal("90.00"))
        exact = {"tenant_id": None,
                 "balance_after": Decimal("90.00")}
        for changes in (
                {"tenant_id": 1},
                {"tenant_id": 999999},
                {"balance_after": None},
                {"balance_after": Decimal("-90.00")},
                {"balance_after": Decimal("-0.01")}):
            with self.subTest(changes=changes):
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    **exact)
                WalletTransaction.objects.filter(pk=leg.pk).update(
                    **changes)
                with self.assertRaises(WalletError):
                    record_driver_payout(
                        driver.id, "10.00",
                        idempotency_key="n105c-key1")
                self.assertEqual(
                    Customer.objects.get(pk=driver.id).wallet_balance,
                    Decimal("90.00"))
        WalletTransaction.objects.filter(pk=leg.pk).update(**exact)
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n105c-key1")
        self.assertEqual(replay.id, payout.id)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))

    def test_deleted_leg_completion_still_exactly_once(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, WalletTransaction

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", idempotency_key="n105c-key2")
        WalletTransaction.objects.filter(
            idempotency_key=f"driverpayout:{payout.id}").delete()
        # Legacy/deleted-leg completion pin (next102 C) kept:
        # replay completes the exact leg once, balance restored
        # to the settled state, second replay moves nothing.
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=Decimal("100.00"))
        replay = record_driver_payout(
            driver.id, "10.00", idempotency_key="n105c-key2")
        self.assertEqual(replay.id, payout.id)
        leg = WalletTransaction.objects.get(
            idempotency_key=f"driverpayout:{payout.id}")
        self.assertIsNone(leg.tenant_id)
        self.assertEqual(leg.balance_after, Decimal("90.00"))
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
        record_driver_payout(
            driver.id, "10.00", idempotency_key="n105c-key2")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
