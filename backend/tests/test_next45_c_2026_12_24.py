"""Kepoli next45 Track C: wallet-service currency lane.

Carried (next44 residual): the currency lane was not swept -- the
wallet service stored whatever ``currency`` a caller passed
("EUR", a list, 123) on the ledger row while the single wallet
balance it moved is MAD, so the journal labelled MAD money as
another currency (or crashed on the column). Every wallet-service
money entry now refuses a non-MAD / non-text currency before any
movement; blank/absent and case respellings of MAD still pass.
Wallet OFF (real-money flag on in tests only).
"""
from decimal import Decimal

from django.core.cache import cache
from django.test import TransactionTestCase, override_settings


@override_settings(WALLET_REAL_MONEY_ENABLED=True)
class Next45CTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        from accounts.models import Customer

        self.sender = Customer.objects.create(
            phone="+212612450001", phone_verified=True,
            wallet_balance=Decimal("100.00"))
        self.recipient = Customer.objects.create(
            phone="+212612450002", phone_verified=True,
            wallet_balance=Decimal("0.00"))

    def test_transfer_currency_strict(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletError, transfer_between_customers)

        for currency in ("EUR", "USD", "MAD!", ["MAD"], 123, True):
            with self.subTest(currency=currency):
                with self.assertRaises(WalletError):
                    transfer_between_customers(
                        self.sender.id, self.recipient.id, "10.00",
                        idempotency_key="n45c-cur", currency=currency)
        self.assertEqual(WalletTransaction.objects.count(), 0)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, Decimal("100.00"))
        # MAD respellings / blank still transfer, stored as MAD.
        out_tx, in_tx = transfer_between_customers(
            self.sender.id, self.recipient.id, "10.00",
            idempotency_key="n45c-cur-clean", currency=" mad ")
        self.assertEqual(out_tx.currency, "MAD")
        self.assertEqual(in_tx.currency, "MAD")

    def test_credit_debit_float_currency_strict(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, credit_wallet,
            debit_wallet, transfer_to_customer)

        calls = (
            lambda cur: credit_wallet(
                self.recipient.id, "5.00", currency=cur),
            lambda cur: debit_wallet(
                self.sender.id, "5.00", currency=cur),
            lambda cur: credit_tenant_float(999001, "5.00", currency=cur),
            lambda cur: transfer_to_customer(
                999001, self.recipient.id, "5.00", currency=cur),
        )
        for call in calls:
            for currency in ("EUR", ["MAD"], 123):
                with self.subTest(currency=currency):
                    with self.assertRaises(WalletError):
                        call(currency)
        self.assertEqual(WalletTransaction.objects.count(), 0)
        self.sender.refresh_from_db()
        self.recipient.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, Decimal("100.00"))
        self.assertEqual(self.recipient.wallet_balance, Decimal("0.00"))
        # Clean MAD credit still works.
        tx = credit_wallet(self.recipient.id, "5.00", currency="mad")
        self.assertEqual(tx.currency, "MAD")
