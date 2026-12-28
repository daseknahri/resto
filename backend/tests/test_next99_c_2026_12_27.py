"""Kepoli next99 Track C: driver/payout/P1.

Residuals (next98 C) verified: settle replay identity
stopped at customer -- a same-key replay carrying a
different reference/note/admin, or an explicit amount
below what was settled (target=min(amount,...) can never
exceed it), silently returned the original as duplicate.
Reverse-settlement strip-collapsed reference and accepted
padded/control note/key, and its replay identity also
stopped at customer. Identity must match now (legacy rows
without the stored field cannot prove a mismatch);
amount >= settled / omitted stays duplicate (documented
min() clamp ambiguity, pinned next96-98, untouched).
Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

from accounts.wallet_service import (
    WalletError,
    reverse_partner_settlement,
    settle_partner_commission,
)


def _existing(reference, note="ok", amount="50.00", actor=1):
    return SimpleNamespace(
        id=7, reference=reference, note=note,
        amount=Decimal(amount), actor_user_id=actor)


class Next99CSettleReplayTests(TransactionTestCase):
    def _call(self, existing=None, actor=1, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="k1", reference="STL-1", note="ok")
        kwargs.update(over)
        if existing is None:
            existing = _existing("settlement:STL-1")
        wallet_tx = SimpleNamespace(customer_id=3)
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=existing), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return settle_partner_commission(actor, 2, **kwargs)

    def test_replay_identity_mismatch_refused(self):
        for over in ({"reference": "STL-2"},
                     {"note": "other"},
                     {"note": ""},
                     {"amount": "10.00"},
                     {"amount": "49.99"}):
            with self.subTest(over=over):
                with self.assertRaises(WalletError):
                    self._call(**over)

    def test_replay_different_admin_refused(self):
        with self.assertRaises(WalletError):
            self._call(actor=9)

    def test_exact_and_clamp_replays_still_duplicate(self):
        for over in ({}, {"amount": "50.00"},
                     {"amount": "80.00"}, {"amount": None}):
            with self.subTest(over=over):
                _p, _w, duplicate = self._call(**over)
                self.assertTrue(duplicate)

    def test_legacy_row_without_identity_fields_duplicate(self):
        _p, _w, duplicate = self._call(
            existing=SimpleNamespace(id=7),
            reference="STL-9", note="x", amount="1.00")
        self.assertTrue(duplicate)


class Next99CReverseTests(TransactionTestCase):
    def _call(self, existing=None, actor=1, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="r1", reference="REV-1", note="ok")
        kwargs.update(over)
        if existing is None:
            existing = _existing("settlement-rev:REV-1")
        wallet_tx = SimpleNamespace(customer_id=3)
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=existing), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return reverse_partner_settlement(actor, 2, **kwargs)

    def test_padded_reference_note_key_refused(self):
        for over in ({"reference": " REV-1"},
                     {"reference": "REV-1 "},
                     {"reference": "REV\x00-1"},
                     {"note": " ok"},
                     {"note": "ok\n"},
                     {"note": "o\x7fk"},
                     {"idempotency_key": " r1"},
                     {"idempotency_key": "r1 "},
                     {"idempotency_key": "r\x001"}):
            with self.subTest(over=over):
                with self.assertRaises(WalletError):
                    self._call(**over)

    def test_replay_identity_mismatch_refused(self):
        for over in ({"reference": "REV-2"},
                     {"note": "other"},
                     {"amount": "10.00"}):
            with self.subTest(over=over):
                with self.assertRaises(WalletError):
                    self._call(**over)
        with self.assertRaises(WalletError):
            self._call(actor=9)

    def test_exact_and_clamp_replays_still_duplicate(self):
        for over in ({}, {"amount": "80.00"}):
            with self.subTest(over=over):
                _p, _w, duplicate = self._call(**over)
                self.assertTrue(duplicate)
