"""Kepoli next56 Track C: shared-wallet entry id strictness.

Fresh: owner_settlement_balance filtered on the raw tenant_id
(Decimal/float truncated onto another tenant's settlement
balance, bool read as tenant 1, Arabic-digit string mapped,
huge id overflowed), _require_p2_tenant looked the raw id up,
counter_topup/reverse int()-truncated customer/tenant ids, and
record_owner_payout's tenant check had no int4 bound (the
journal tenant column is IntegerField). Strict ids at the
service boundary (tenant int4, customer bigint, ASCII digit
strings canonicalise), licence gate first on money doors.
Nothing enabled -- wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase, override_settings

AR1 = "\u0661"
ON = dict(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=True)


class Next56CTests(TransactionTestCase):
    def test_settlement_balance_tenant_strict(self):
        from accounts.shared_wallet import owner_settlement_balance
        from accounts.wallet_service import WalletError

        for bad in (Decimal("1.9"), 1.9, True, AR1, 2 ** 31, 0, -1,
                    None, "x", [1], "9" * 30):
            with self.subTest(tenant_id=repr(bad)):
                with self.assertRaises(WalletError):
                    owner_settlement_balance(bad)
        self.assertEqual(owner_settlement_balance(999999),
                         Decimal("0.00"))
        self.assertEqual(owner_settlement_balance("999999"),
                         Decimal("0.00"))

    def test_money_doors_refuse_garbage_ids_after_gate(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError

        with override_settings(**ON):
            for bad in (Decimal("1.9"), True, AR1, 2 ** 31, 0):
                with self.subTest(tenant_id=repr(bad)):
                    with self.assertRaises(WalletError):
                        sw.record_owner_payout(
                            tenant_id=bad, amount="10.00",
                            idempotency_key="n56c-payout")
                    with self.assertRaises(WalletError):
                        sw.counter_topup(
                            tenant_id=bad, customer_id=1,
                            amount="10.00",
                            idempotency_key="n56c-topup")
                    with self.assertRaises(WalletError):
                        sw.reverse_counter_topup(
                            tenant_id=bad, customer_id=1,
                            amount="10.00",
                            idempotency_key="n56c-rev")
            for bad_customer in (Decimal("1.9"), 1.9, True, AR1,
                                 2 ** 63, 0, None):
                with self.subTest(customer_id=repr(bad_customer)):
                    with self.assertRaises(WalletError):
                        sw.post_order_payment(
                            tenant_id=1, customer_id=bad_customer,
                            amount="10.00", group_key="n56c-pay")
                    with self.assertRaises(WalletError):
                        sw.post_refund(
                            tenant_id=1, customer_id=bad_customer,
                            amount="10.00", group_key="n56c-ref")
            for bad_tenant in (Decimal("1.9"), True, AR1, 2 ** 31, 0):
                with self.subTest(post_tenant=repr(bad_tenant)):
                    with self.assertRaises(WalletError):
                        sw.post_order_payment(
                            tenant_id=bad_tenant, customer_id=1,
                            amount="10.00", group_key="n56c-pay2")
