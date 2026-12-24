"""Kepoli next50 Track C: wallet id boundary.

Carried (next49 residual): wallet ``_coerce_id`` int()-truncated
Decimal ids (42.9 -> customer 42, moving their money) and
accepted negative/zero/huge/underscore/plus spellings (huge
crashed at the ORM/column). The tenant_id / actor_user_id
kwargs were not coerced at all and stored verbatim into
IntegerFields after money moved. Boundary at entry, before any
row or movement: positive ints in column range (customer
bigint, tenant/actor int4), digit strings canonicalise, blank
optional tenant/actor is absent. Nothing enabled -- wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase

_phone_seq = itertools.count(600500010)


class Next50CTests(TransactionTestCase):
    def _customer(self, balance="100.00"):
        from accounts.models import Customer

        return Customer.objects.create(
            name="Wallet Id", phone="+212" + str(next(_phone_seq)),
            phone_verified=True, wallet_balance=Decimal(balance))

    def test_coerce_id_strict(self):
        from accounts.wallet_service import WalletError, _coerce_id

        for bad in (Decimal("42"), Decimal("42.9"), 0, -1, 2 ** 63,
                    "4_2", "+42", "42.0", "", None, [42], "9" * 20,
                    True, 42.0):
            with self.subTest(value=bad):
                with self.assertRaises(WalletError):
                    _coerce_id(bad, "customer")
        self.assertEqual(_coerce_id(42, "customer"), 42)
        self.assertEqual(_coerce_id("42", "customer"), 42)
        self.assertEqual(_coerce_id(" 0042 ", "customer"), 42)

    def test_tenant_actor_kwargs_refused_before_movement(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletError, credit_tenant_float, credit_wallet,
            debit_wallet, transfer_to_customer)

        customer = self._customer()
        for bad in (1.9, True, "x", 0, -2, 2 ** 31, Decimal("7")):
            with self.subTest(tenant_id=bad):
                with self.assertRaises(WalletError):
                    credit_wallet(customer.id, "10.00",
                                  tx_type="refund", tenant_id=bad,
                                  require_verified=False)
                with self.assertRaises(WalletError):
                    debit_wallet(customer.id, "10.00", tenant_id=bad)
        customer.refresh_from_db()
        self.assertEqual(customer.wallet_balance, Decimal("100.00"))
        self.assertEqual(WalletTransaction.objects.count(), 0)
        # Actor garbage refuses at entry, before tenant lookup.
        with self.assertRaises(WalletError):
            credit_tenant_float(999999, "10.00", actor_user_id="x")
        with self.assertRaises(WalletError):
            transfer_to_customer(999999, customer.id, "10.00",
                                 actor_user_id=1.9)
        # Digit-string tenant canonicalises and stores as int;
        # blank tenant is absent (refund lane, wallet still OFF).
        tx = credit_wallet(customer.id, "10.00", tx_type="refund",
                           tenant_id="123", require_verified=False)
        self.assertEqual(tx.tenant_id, 123)
        tx = credit_wallet(customer.id, "10.00", tx_type="refund",
                           tenant_id="", require_verified=False)
        self.assertIsNone(tx.tenant_id)
