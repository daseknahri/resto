"""Kepoli next95 Track C: cash-topup backdating + replay identity.

Residual (next94 C): received_at absurd-past was unbounded at
both doors (cash "received" in 2000 recorded today, backdating
the receipt ledger); replay amount mismatch verified as pinned
deliberate design (R13-G4 warn-never-block + settlement test
test_replay_different_amount_returns_original) -- kept, not
re-litigated. Fresh same replay: a same-key replay carrying a
DIFFERENT receipt_reference silently returned the original
receipt as duplicate, telling the admin a second receipt was
recorded when it was not (reference identity is 409-guarded on
the fresh path). Aware received_at within the last 366 days
only, and replay reference identity must match, refused at
entry / on replay. Wallet OFF.
"""
from datetime import datetime, timedelta, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.wallet_service import WalletError, record_cash_topup


class Next95CCashTopupTests(TransactionTestCase):
    _received = None

    def _call(self, **over):
        if self._received is None:
            type(self)._received = timezone.now()
        kwargs = dict(
            admin_user_id=1, tenant_id=2, customer_id=3,
            amount="100.00", receipt_reference="CASH-1",
            received_at=self._received, note="ok",
            idempotency_key="cashtopup:2:3:k1")
        kwargs.update(over)
        return record_cash_topup(**kwargs)

    def test_absurd_past_received_at_refused_at_entry(self):
        for value in (timezone.now() - timedelta(days=367),
                      timezone.now() - timedelta(days=3650),
                      datetime(2000, 1, 1, tzinfo=dt_tz.utc)):
            with self.subTest(value=value):
                with self.assertRaises(WalletError):
                    self._call(received_at=value)

    def test_recent_past_proceeds_past_belts(self):
        # Fitting values pass the entry belts and reach the
        # tenant lookup, which fails here (no such tenant in
        # the throwaway DB) -- never a WalletError belt.
        for over in ({},
                     {"received_at": timezone.now()
                      - timedelta(days=30)},
                     {"received_at": timezone.now()
                      - timedelta(days=365)}):
            with self.subTest(over=repr(over)):
                with self.assertRaises(Exception) as ctx:
                    self._call(**over)
                self.assertNotIsInstance(ctx.exception, WalletError)

    def _replay(self, **over):
        if self._received is None:
            type(self)._received = timezone.now()
        existing = SimpleNamespace(
            id=9, customer_id=3, tenant_id=2,
            amount=Decimal("100.00"),
            receipt_reference="CASH-1",
            received_at=self._received, note="ok",
            wallet_transaction_id=None,
            settled_amount=Decimal("0.00"))
        fake = MagicMock()
        fake.objects.filter.return_value.first.return_value = existing
        with patch("accounts.models.PartnerCashReceipt", fake), \
                patch("accounts.wallet_service.unsettled_commission",
                      return_value=Decimal("0.00")):
            return self._call(**over)

    def test_replay_different_reference_refused(self):
        for ref in ("CASH-2", "cash-1", " CASH-2 "):
            with self.subTest(ref=ref):
                with self.assertRaises(WalletError):
                    self._replay(receipt_reference=ref)

    def test_replay_same_reference_duplicate(self):
        result = self._replay()
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["receipt"].id, 9)

    def test_replay_different_amount_refused_union(self):
        # Union 28 Dec: heavy24 replay-payload identity supersedes
        # the R13-G4 warn-never-block pin -- a same-key replay with
        # a different amount refuses like reference identity does,
        # instead of telling the admin a second receipt recorded.
        with self.assertRaises(WalletError):
            self._replay(amount="150.00")
