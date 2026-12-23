"""Kepoli next33 Track B: wallet-service + serializer sub-cent sweep.

Carried (next32 residual): the wallet service boundary _money()
still HALF_UP-rounded sub-cent amounts, so any caller that reached
credit/debit/transfer without a view-level guard silently moved
10.02 for a 10.015 request -- every view lane refuses sub-cent
since next8/31/32. The service boundary now refuses too (stored
balances/totals are cent-exact columns, so internal reads are
unaffected).
Fresh: QuantizedMoneyField (drawer amount + invoice_amount
serializers) pre-quantized over-precision input, rounding a
sub-cent drawer/invoice amount instead of refusing -- the last
serializer lane of the same family. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next33BTests(TransactionTestCase):
    def _customer(self, phone):
        from accounts.models import Customer

        return Customer.objects.create(
            name="N33B", phone=phone, phone_verified=True,
            wallet_balance=Decimal("500.00"))

    def test_wallet_service_subcent_refused(self):
        from accounts.wallet_service import (
            WalletError, credit_wallet, debit_wallet)

        customer = self._customer("+212600033001")
        with self.assertRaises(WalletError):
            credit_wallet(
                customer.id, "10.015", tx_type="refund",
                idempotency_key="n33b-credit-subcent")
        with self.assertRaises(WalletError):
            debit_wallet(
                customer.id, Decimal("10.015"),
                idempotency_key="n33b-debit-subcent")
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("500.00"))
        # Cent-exact refund credit still moves (wallet OFF exempt).
        tx = credit_wallet(
            customer.id, "10.01", tx_type="refund",
            idempotency_key="n33b-credit-exact")
        self.assertEqual(tx.amount, Decimal("10.01"))

    def test_quantized_money_field_subcent_refused(self):
        from rest_framework import serializers

        from config.drf_fields import QuantizedMoneyField

        field = QuantizedMoneyField(
            max_digits=10, decimal_places=2,
            min_value=Decimal("0.01"))
        for bad in ("10.015", "0.005", True, [1]):
            with self.subTest(value=bad):
                with self.assertRaises(serializers.ValidationError):
                    field.to_internal_value(bad)
        self.assertEqual(
            field.to_internal_value("10.01"), Decimal("10.01"))
