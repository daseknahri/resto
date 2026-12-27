"""Kepoli next100 Track C: driver/payout/P1.

Residuals (next99 C) verified: settle/reverse replay
identity read the platform row only -- a stored non-MAD
currency (settle/reverse have no currency input, stored
MAD always) or a wallet leg carrying a different
reference/note/amount/currency still returned duplicate.
And the wallet-leg reference truncated [:100] while the
platform row holds [:120]: references are capped at 100
chars, so a 90-100 char settle reference (86-100 reverse)
truncated on the wallet leg and distinct long references
sharing a prefix collapsed into one wallet label lane
(cash-topup next93 C hash shape). Identity must match on
both legs now (legacy rows without the stored field
cannot prove a mismatch; a legacy truncated wallet label
still proves identity once the platform reference
matched); a long reference hashes to a distinct bounded
wallet label. Settle clamp ambiguity stays pinned
(next96-99, untouched). Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from accounts.wallet_service import (
    WalletError,
    reverse_partner_settlement,
    settle_partner_commission,
)


def _existing(reference, note="ok", amount="50.00", actor=1,
              currency="MAD"):
    return SimpleNamespace(
        id=7, reference=reference, note=note,
        amount=Decimal(amount), actor_user_id=actor,
        currency=currency)


def _wallet_tx(reference, note="ok", amount="50.00",
               currency="MAD"):
    return SimpleNamespace(
        customer_id=3, reference=reference, note=note,
        amount=Decimal(amount), currency=currency)


class Next100CSettleReplayTests(TransactionTestCase):
    def _call(self, existing=None, wallet_tx=None, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="k1", reference="STL-1", note="ok")
        kwargs.update(over)
        if existing is None:
            existing = _existing("settlement:STL-1")
        if wallet_tx is None:
            wallet_tx = _wallet_tx("settlement:STL-1")
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=existing), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return settle_partner_commission(1, 2, **kwargs)

    def test_replay_currency_mismatch_refused(self):
        with self.assertRaises(WalletError):
            self._call(existing=_existing(
                "settlement:STL-1", currency="EUR"))

    def test_replay_wallet_leg_mismatch_refused(self):
        for wallet_tx in (
                _wallet_tx("settlement:OTHER"),
                _wallet_tx("settlement:STL-1", note="other"),
                _wallet_tx("settlement:STL-1", amount="10.00"),
                _wallet_tx("settlement:STL-1", currency="EUR")):
            with self.subTest(wallet_tx=wallet_tx):
                with self.assertRaises(WalletError):
                    self._call(wallet_tx=wallet_tx)

    def test_exact_replay_still_duplicate(self):
        _p, _w, duplicate = self._call()
        self.assertTrue(duplicate)
        _p, _w, duplicate = self._call(
            existing=SimpleNamespace(id=7),
            wallet_tx=SimpleNamespace(customer_id=3))
        self.assertTrue(duplicate)


class Next100CReverseReplayTests(TransactionTestCase):
    def _call(self, existing=None, wallet_tx=None, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="r1", reference="REV-1", note="ok")
        kwargs.update(over)
        if existing is None:
            existing = _existing("settlement-rev:REV-1")
        if wallet_tx is None:
            wallet_tx = _wallet_tx("settlement-rev:REV-1")
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=existing), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return reverse_partner_settlement(1, 2, **kwargs)

    def test_replay_currency_mismatch_refused(self):
        with self.assertRaises(WalletError):
            self._call(existing=_existing(
                "settlement-rev:REV-1", currency="EUR"))

    def test_replay_wallet_leg_mismatch_refused(self):
        for wallet_tx in (
                _wallet_tx("settlement-rev:OTHER"),
                _wallet_tx("settlement-rev:REV-1", note="x"),
                _wallet_tx("settlement-rev:REV-1",
                           amount="10.00"),
                _wallet_tx("settlement-rev:REV-1",
                           currency="EUR")):
            with self.subTest(wallet_tx=wallet_tx):
                with self.assertRaises(WalletError):
                    self._call(wallet_tx=wallet_tx)

    def test_exact_replay_still_duplicate(self):
        _p, _w, duplicate = self._call()
        self.assertTrue(duplicate)


class Next100CLongReferenceLabelTests(TransactionTestCase):
    def _settle_wallet_reference(self, reference):
        captured = {}

        def fake_debit(customer_id, amount, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(id=9)

        bal = MagicMock()
        bal.balance = Decimal("500.00")
        cust = SimpleNamespace(wallet_balance=Decimal("500.00"))
        customer = MagicMock()
        customer.objects.select_for_update.return_value.get \
            .return_value = cust
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform", return_value=None), \
                patch("accounts.wallet_service."
                      "_platform_balance_locked",
                      return_value=bal), \
                patch("accounts.wallet_service.Customer",
                      customer), \
                patch("accounts.wallet_service."
                      "_require_verified"), \
                patch("accounts.wallet_service."
                      "unsettled_commission",
                      return_value=Decimal("500.00")), \
                patch("accounts.wallet_service.debit_wallet",
                      side_effect=fake_debit), \
                patch("accounts.models."
                      "PlatformBalanceTransaction.objects") as pobjs, \
                patch("accounts.wallet_service."
                      "_log_settlement_action"):
            pobjs.create.return_value = SimpleNamespace(id=8)
            settle_partner_commission(
                1, 2, customer_id=3, amount="50.00",
                idempotency_key="k-long", reference=reference,
                note="ok")
        return captured["reference"]

    def test_long_settle_references_distinct_wallet_labels(self):
        prefix = "R" * 95
        label_a = self._settle_wallet_reference(prefix + "AAAAA")
        label_b = self._settle_wallet_reference(prefix + "BBBBB")
        self.assertLessEqual(len(label_a), 100)
        self.assertLessEqual(len(label_b), 100)
        self.assertNotEqual(label_a, label_b)
        short = self._settle_wallet_reference("STL-1")
        self.assertEqual(short, "settlement:STL-1")

    def _reverse_wallet_reference(self, reference):
        captured = {}

        def fake_credit(customer_id, amount, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(id=9)

        bal = MagicMock()
        bal.balance = Decimal("500.00")
        cust = SimpleNamespace(wallet_balance=Decimal("500.00"))
        customer = MagicMock()
        customer.objects.select_for_update.return_value.get \
            .return_value = cust
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform", return_value=None), \
                patch("accounts.wallet_service."
                      "_platform_balance_locked",
                      return_value=bal), \
                patch("accounts.wallet_service.Customer",
                      customer), \
                patch("accounts.wallet_service."
                      "_require_verified"), \
                patch("accounts.wallet_service."
                      "_settlement_sums",
                      return_value=(Decimal("500.00"),
                                    Decimal("0.00"))), \
                patch("accounts.wallet_service.credit_wallet",
                      side_effect=fake_credit), \
                patch("accounts.models."
                      "PlatformBalanceTransaction.objects") as pobjs, \
                patch("accounts.wallet_service."
                      "_log_settlement_action"):
            pobjs.create.return_value = SimpleNamespace(id=8)
            reverse_partner_settlement(
                1, 2, customer_id=3, amount="50.00",
                idempotency_key="r-long", reference=reference,
                note="ok")
        return captured["reference"]

    def test_long_reverse_references_distinct_wallet_labels(self):
        prefix = "R" * 95
        label_a = self._reverse_wallet_reference(prefix + "AAAAA")
        label_b = self._reverse_wallet_reference(prefix + "BBBBB")
        self.assertLessEqual(len(label_a), 100)
        self.assertLessEqual(len(label_b), 100)
        self.assertNotEqual(label_a, label_b)
        short = self._reverse_wallet_reference("REV-1")
        self.assertEqual(short, "settlement-rev:REV-1")
