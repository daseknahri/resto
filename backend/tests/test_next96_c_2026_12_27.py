"""Kepoli next96 Track C: replay identity + naive received_at.

Residual (next95 C): a same-key cash-topup replay carrying a
different received_at/note silently returned the original as
duplicate (receipt identity fields, same shape as the next95
receipt_reference belt); a replay asking settle_up_to > 0
when the original settled nothing (or less than it settled)
silently dropped the settle leg; the view door made a naive
received_at aware as UTC -- and _tz.utc no longer
exists in this Django, so naive crashed 500 (FE sends
offset ISO via toISOString). Replay identity must match and naive is
refused now. Amount mismatch stays pinned warn-only
(R13-G4); settle_up_to above the settled amount stays
duplicate (the documented min() clamp makes it ambiguous).
Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.views import AdminCashTopupView
from accounts.wallet_service import WalletError, record_cash_topup


class Next96CReplayTests(TransactionTestCase):
    def setUp(self):
        self.received = timezone.now() - timedelta(hours=2)

    def _call(self, **over):
        kwargs = dict(
            admin_user_id=1, tenant_id=2, customer_id=3,
            amount="100.00", receipt_reference="CASH-1",
            received_at=self.received, note="ok",
            idempotency_key="cashtopup:2:3:k1")
        kwargs.update(over)
        return record_cash_topup(**kwargs)

    def _replay(self, settled="0.00", **over):
        existing = SimpleNamespace(
            id=9, customer_id=3, tenant_id=2,
            amount=Decimal("100.00"),
            receipt_reference="CASH-1",
            received_at=self.received, note="ok",
            wallet_transaction_id=None,
            settled_amount=Decimal(settled))
        fake = MagicMock()
        fake.objects.filter.return_value.first.return_value = existing
        with patch("accounts.models.PartnerCashReceipt", fake), \
                patch("accounts.wallet_service.unsettled_commission",
                      return_value=Decimal("0.00")):
            return self._call(**over)

    def test_replay_different_received_at_refused(self):
        for delta in (timedelta(hours=1), timedelta(days=1),
                      timedelta(seconds=1)):
            with self.subTest(delta=delta):
                with self.assertRaises(WalletError):
                    self._replay(
                        received_at=self.received + delta)

    def test_replay_different_note_refused(self):
        for note in ("other", "", "okay"):
            with self.subTest(note=note):
                with self.assertRaises(WalletError):
                    self._replay(note=note)

    def test_replay_settle_never_ran_refused(self):
        # Original settled nothing; a replay asking to settle
        # would silently drop the settle leg.
        with self.assertRaises(WalletError):
            self._replay(settle_up_to="50.00")

    def test_replay_settle_below_settled_refused(self):
        # settled = min(settle_up_to, ...) <= settle_up_to, so
        # settle_up_to below the settled amount cannot be the
        # same request.
        with self.assertRaises(WalletError):
            self._replay(settled="60.00", settle_up_to="50.00")

    def test_replay_same_identity_duplicate(self):
        result = self._replay()
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["receipt"].id, 9)

    def test_replay_settle_clamp_lane_duplicate(self):
        # settle_up_to >= settled is the documented clamp
        # shape (or a regenerated retry) -- duplicate kept.
        for settled, settle in (("60.00", "60.00"),
                                ("60.00", "100.00")):
            with self.subTest(settled=settled, settle=settle):
                result = self._replay(
                    settled=settled, settle_up_to=settle)
                self.assertTrue(result["duplicate"])

    def test_replay_amount_mismatch_refused_union(self):
        # Union 28 Dec: heavy24 replay-payload identity supersedes
        # the warn-never-block pin (see next95 C).
        from accounts.wallet_service import WalletError
        with self.assertRaises(WalletError):
            self._replay(amount="150.00")


class Next96CViewNaiveTests(TransactionTestCase):
    def _post(self, received_at):
        req = SimpleNamespace(
            data={
                "tenant_id": 2, "amount": "100.00",
                "currency": "MAD", "receipt_reference": "CASH-1",
                "received_at": received_at, "note": "ok",
            },
            user=SimpleNamespace(id=1))
        customer = MagicMock()
        customer.DoesNotExist = type(
            "DoesNotExist", (Exception,), {})
        customer.objects.filter.return_value.exists.return_value \
            = False
        with patch("accounts.views._resolve_settlement_customer",
                   return_value=(3, None)), patch(
                "accounts.models.Customer", customer), patch(
                "accounts.wallet_service.record_cash_topup",
                side_effect=RuntimeError("reached-service")):
            try:
                resp = AdminCashTopupView().post(req)
            except RuntimeError:
                return None
        return resp

    def test_naive_received_at_refused(self):
        for value in ("2026-12-08T10:00:00",
                      "2026-12-08 10:00:00"):
            with self.subTest(value=value):
                resp = self._post(value)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_aware_received_at_proceeds_past_belt(self):
        for value in ("2026-12-08T10:00:00Z",
                      "2026-12-08T10:00:00+01:00"):
            with self.subTest(value=value):
                self.assertIsNone(self._post(value))
