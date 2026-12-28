"""Kepoli next97 Track C: replay admin/settle identity belts.

Residual (next96 C): a same-key cash-topup replay under a
different admin_user_id silently returned the original as
duplicate (received_by is receipt identity; the no-key
server fingerprint already includes the admin id, and the
FE keeps its explicit key only within one admin's submit);
the view door strip()-coerced a padded received_at text.
Fresh provable sub-lane of the settle ambiguity: a replay
with settle_up_to omitted/0 when the original settled > 0
cannot be the same request (settled <= settle_up_to), yet
returned duplicate. settle_up_to >= settled stays duplicate
(documented min() clamp ambiguity, pinned next96); amount
mismatch stays pinned warn-only. Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.views import AdminCashTopupView
from accounts.wallet_service import WalletError, record_cash_topup


class Next97CReplayTests(TransactionTestCase):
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

    def _replay(self, settled="0.00", received_by=1, **over):
        existing = SimpleNamespace(
            id=9, customer_id=3, tenant_id=2,
            amount=Decimal("100.00"),
            receipt_reference="CASH-1",
            received_at=self.received, note="ok",
            received_by_user_id=received_by,
            wallet_transaction_id=None,
            settled_amount=Decimal(settled))
        fake = MagicMock()
        fake.objects.filter.return_value.first.return_value = existing
        with patch("accounts.models.PartnerCashReceipt", fake), \
                patch("accounts.wallet_service.unsettled_commission",
                      return_value=Decimal("0.00")):
            return self._call(**over)

    def test_replay_different_admin_refused(self):
        for admin in (2, 99):
            with self.subTest(admin=admin):
                with self.assertRaises(WalletError):
                    self._replay(admin_user_id=admin)

    def test_replay_same_admin_duplicate(self):
        result = self._replay()
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["receipt"].id, 9)

    def test_replay_settle_omitted_but_settled_refused(self):
        with self.assertRaises(WalletError):
            self._replay(settled="60.00")

    def test_replay_settle_zero_but_settled_refused(self):
        with self.assertRaises(WalletError):
            self._replay(settled="60.00", settle_up_to="0.00")

    def test_replay_settle_omitted_nothing_settled_duplicate(self):
        result = self._replay(settled="0.00")
        self.assertTrue(result["duplicate"])

    def test_replay_settle_clamp_lane_still_duplicate(self):
        for settled, settle in (("60.00", "60.00"),
                                ("60.00", "100.00")):
            with self.subTest(settled=settled, settle=settle):
                result = self._replay(
                    settled=settled, settle_up_to=settle)
                self.assertTrue(result["duplicate"])


class Next97CViewPaddedTests(TransactionTestCase):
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

    def test_padded_received_at_refused(self):
        for value in (" 2026-12-08T10:00:00Z",
                      "2026-12-08T10:00:00Z ",
                      " 2026-12-08T10:00:00+01:00 ",
                      "\t2026-12-08T10:00:00Z"):
            with self.subTest(value=repr(value)):
                resp = self._post(value)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_received_at_proceeds_past_belt(self):
        for value in ("2026-12-08T10:00:00Z",
                      "2026-12-08T10:00:00+01:00"):
            with self.subTest(value=value):
                self.assertIsNone(self._post(value))
