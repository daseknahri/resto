"""Kepoli next62 Track C: shared-wallet journal text bounds.

Fresh (next60/61 C residual): shared_wallet._post stored
group_key/reference/note verbatim past their 160/160/200
columns, and counter_topup / reverse_counter_topup /
post_order_payment / post_refund accepted unbounded
idempotency/group keys and reference/note -- overlong values
crashed on the column (or, for the reversal reference,
truncated and collapsed distinct originals). Refuse overlong
before any lookup or mutation; at-bound text still passes.
Wallet flags OFF by default; entry validation sits after the
licence gate so OFF behaviour is unchanged.
"""
from decimal import Decimal

from django.test import TransactionTestCase, override_settings


class Next62CTests(TransactionTestCase):
    def test_journal_text_bounds(self):
        from accounts.shared_wallet import _strict_journal_text
        from accounts.wallet_service import WalletError

        self.assertEqual(
            _strict_journal_text("x" * 160, "group_key", 160,
                                 required=True),
            "x" * 160)
        self.assertEqual(
            _strict_journal_text("  key  ", "group_key", 160,
                                 required=True),
            "key")
        self.assertEqual(
            _strict_journal_text(None, "reference", 160), "")
        self.assertEqual(
            _strict_journal_text("x" * 200, "note", 200),
            "x" * 200)
        for bad, limit, required in (
                ("x" * 161, 160, True), ("x" * 201, 200, False),
                ("", 160, True), ("   ", 160, True),
                (None, 160, True), (123, 160, True),
                (["x"], 160, False), (True, 160, False)):
            with self.subTest(value=str(bad)[:20]):
                with self.assertRaises(WalletError):
                    _strict_journal_text(
                        bad, "field", limit, required=required)

    def test_post_and_entry_refuse_overlong(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError

        legs = [("customer_wallet", Decimal("1.00")),
                ("owner_settlement", Decimal("-1.00"))]
        with self.assertRaises(WalletError):
            sw._post("x" * 161, "counter_topup", legs)
        with self.assertRaises(WalletError):
            sw._post("ok", "counter_topup", legs,
                     reference="x" * 161)
        with self.assertRaises(WalletError):
            sw._post("ok", "counter_topup", legs,
                     note="x" * 201)

        # Entry doors refuse before tenant/customer lookup once
        # the licence gate passes (flags on for this proof only).
        with override_settings(SHARED_WALLET_ENABLED=True,
                               WALLET_REAL_MONEY_ENABLED=True):
            with self.assertRaises(WalletError):
                sw.counter_topup(
                    tenant_id=1, customer_id=1, amount="50.00",
                    idempotency_key="k" * 161)
            with self.assertRaises(WalletError):
                sw.reverse_counter_topup(
                    tenant_id=1, customer_id=1, amount="50.00",
                    idempotency_key="k" * 161)
            with self.assertRaises(WalletError):
                sw.post_order_payment(
                    tenant_id=1, customer_id=1, amount="50.00",
                    group_key="g" * 161)
            with self.assertRaises(WalletError):
                sw.post_refund(
                    tenant_id=1, customer_id=1, amount="50.00",
                    group_key="g" * 161)


    def test_derived_wallet_keys_distinct(self):
        from accounts.shared_wallet import (
            _reversal_reference, _wallet_leg_key)

        # Short keys keep the historical form (replay parity).
        self.assertEqual(_wallet_leg_key("abc"), "abc:w")
        self.assertEqual(
            _reversal_reference("abc"), "reverses:abc")
        # Long journal keys (<=160) still fit the wallet
        # transaction key column (120) without collapsing keys
        # that differ only near the tail.
        key_a = "k" * 159 + "a"
        key_b = "k" * 159 + "b"
        self.assertLessEqual(len(_wallet_leg_key(key_a)), 120)
        self.assertNotEqual(
            _wallet_leg_key(key_a), _wallet_leg_key(key_b))
        self.assertEqual(
            _wallet_leg_key(key_a), _wallet_leg_key(key_a))
        # Reversal references stay within 160 and distinct per
        # original, never truncated into a collision.
        self.assertLessEqual(len(_reversal_reference(key_a)), 160)
        self.assertNotEqual(
            _reversal_reference(key_a), _reversal_reference(key_b))
        self.assertEqual(
            _reversal_reference(key_a), _reversal_reference(key_a))
