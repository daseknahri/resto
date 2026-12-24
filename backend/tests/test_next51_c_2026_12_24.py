"""Kepoli next51 Track C: settlement/payout wallet id boundary.

Carried (next50 residual shape): next50 put ``_coerce_id`` at the
credit/debit/float/transfer entries, but the settlement/payout
lanes were not swept -- payout_to_customer, record_cash_topup,
settle_partner_commission and reverse_partner_settlement still
int()-truncated Decimal customer ids in replay checks, crashed
or stored verbatim actor/tenant/admin ids into IntegerFields,
and record_cash_topup's receipt customer_id is int4. Boundary
at entry, before any lookup or movement; digit strings
canonicalise, blank optional actor is absent. Wallet OFF.
"""
from decimal import Decimal

from django.test import TransactionTestCase


class Next51CTests(TransactionTestCase):
    def test_payout_ids_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, payout_to_customer)

        for actor, customer in (
                (1, Decimal("42.9")), (1, 0), (1, -1),
                (1, 2 ** 63), ("x", 42), (1.9, 42),
                (True, 42), (2 ** 31, 42)):
            with self.subTest(actor=actor, customer=customer):
                with self.assertRaises(WalletError) as ctx:
                    payout_to_customer(
                        actor, customer, "10.00",
                        idempotency_key="n51-payout",
                        reference="n51")
                self.assertIn("invalid", str(ctx.exception))
        # Blank optional actor is absent, not garbage: the call
        # passes the id boundary and reaches the wallet-OFF gate /
        # customer lookup, never an invalid-id refusal.
        from accounts.models import Customer

        with self.assertRaises(
                (WalletError, Customer.DoesNotExist)) as ctx:
            payout_to_customer(
                "", 42, "10.00", idempotency_key="n51-payout2",
                reference="n51")
        self.assertNotIn("invalid", str(ctx.exception))

    def test_settlement_ids_refused_at_entry(self):
        from django.utils import timezone

        from accounts.wallet_service import (
            WalletError, record_cash_topup,
            reverse_partner_settlement, settle_partner_commission)

        now = timezone.now()
        for kwargs in (
                {"admin_user_id": "x", "tenant_id": 7,
                 "customer_id": 42},
                {"admin_user_id": None, "tenant_id": 7,
                 "customer_id": 42},
                {"admin_user_id": 1, "tenant_id": 1.9,
                 "customer_id": 42},
                {"admin_user_id": 1, "tenant_id": 7,
                 "customer_id": Decimal("42.9")},
                {"admin_user_id": 1, "tenant_id": 7,
                 "customer_id": 2 ** 31}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(WalletError) as ctx:
                    record_cash_topup(
                        amount="10.00", receipt_reference="n51",
                        received_at=now,
                        idempotency_key="n51-topup", **kwargs)
                self.assertIn("invalid", str(ctx.exception))
        for fn in (settle_partner_commission,
                   reverse_partner_settlement):
            for actor, tenant, customer in (
                    (1, 7, Decimal("42.9")), (1, "x", 42),
                    (1.9, 7, 42), (1, 2 ** 31, 42),
                    (1, 7, 0)):
                with self.subTest(fn=fn.__name__, actor=actor,
                                  tenant=tenant, customer=customer):
                    with self.assertRaises(WalletError) as ctx:
                        fn(actor, tenant, customer_id=customer,
                           amount="10.00",
                           idempotency_key="n51-settle",
                           reference="n51")
                    self.assertIn("invalid", str(ctx.exception))
