"""Kepoli next98 Track C: driver/payout/P1.

Residual (next97 C) verified: padded receipt_reference/
note/idempotency_key strip-collapsed at the cash-topup
view + service, so a respelled replay returned the
original as duplicate and distinct padded keys shared one
replay lane (FE trims the free-typed reference via
v-model.trim, sends a generated exact key, and sends no
note). Fresh sibling: the settle-commission view/service
strip-collapsed reference/key the same way. Exact text
only now at both doors; control characters in reference/
note/key refuse too. settle_up_to >= settled stays
duplicate (documented min() clamp ambiguity, pinned
next96/97 -- re-verified below, untouched). Wallet OFF.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from django.utils import timezone

from accounts.views import AdminCashTopupView, AdminSettleCommissionView
from accounts.wallet_service import (
    WalletError,
    record_cash_topup,
    settle_partner_commission,
)

PADDED = (" CASH-1", "CASH-1 ", "\tCASH-1", "CASH-1\n")


class Next98CCashTopupServiceTests(TransactionTestCase):
    def setUp(self):
        self.received = timezone.now() - timedelta(hours=2)

    def _replay(self, **over):
        kwargs = dict(
            admin_user_id=1, tenant_id=2, customer_id=3,
            amount="100.00", receipt_reference="CASH-1",
            received_at=self.received, note="ok",
            idempotency_key="cashtopup:2:3:k1")
        kwargs.update(over)
        existing = SimpleNamespace(
            id=9, customer_id=3, tenant_id=2,
            amount=Decimal("100.00"),
            receipt_reference="CASH-1",
            received_at=self.received, note="ok",
            received_by_user_id=1,
            wallet_transaction_id=None,
            settled_amount=Decimal("60.00"))
        fake = MagicMock()
        fake.objects.filter.return_value.first.return_value = existing
        with patch("accounts.models.PartnerCashReceipt", fake), \
                patch("accounts.wallet_service.unsettled_commission",
                      return_value=Decimal("0.00")):
            return record_cash_topup(**kwargs)

    def test_padded_reference_refused_not_collapsed(self):
        for value in PADDED + ("CASH\x00-1", "CASH\x7f-1"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._replay(receipt_reference=value)

    def test_padded_note_refused_not_collapsed(self):
        for value in (" ok", "ok ", "\tok", "o\x00k"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._replay(note=value)

    def test_padded_key_refused_not_collapsed(self):
        for value in (" cashtopup:2:3:k1",
                      "cashtopup:2:3:k1 ",
                      "cashtopup:2:3:k1\n"):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._replay(idempotency_key=value)

    def test_exact_replay_and_settle_clamp_still_duplicate(self):
        result = self._replay(settle_up_to="100.00")
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["receipt"].id, 9)


class Next98CSettleServiceTests(TransactionTestCase):
    def _call(self, **over):
        kwargs = dict(
            customer_id=3, amount="10.00",
            idempotency_key="k1", reference="STL-1", note="ok")
        kwargs.update(over)
        existing = SimpleNamespace(id=7)
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=existing):
            return settle_partner_commission(1, 2, **kwargs)

    def test_padded_reference_note_key_refused(self):
        for over in ({"reference": " STL-1"},
                     {"reference": "STL-1 "},
                     {"reference": "STL\x00-1"},
                     {"note": " ok"},
                     {"note": "ok\n"},
                     {"idempotency_key": " k1"},
                     {"idempotency_key": "k1 "}):
            with self.subTest(over=over):
                with self.assertRaises(WalletError):
                    self._call(**over)

    def test_exact_settle_replay_still_duplicate(self):
        _platform, _wallet, duplicate = self._call()
        self.assertTrue(duplicate)


def _customer_mock():
    customer = MagicMock()
    customer.DoesNotExist = type("DoesNotExist", (Exception,), {})
    customer.objects.filter.return_value.exists.return_value = False
    return customer


class Next98CViewTests(TransactionTestCase):
    def _topup(self, **over):
        data = {
            "tenant_id": 2, "amount": "100.00",
            "currency": "MAD", "receipt_reference": "CASH-1",
            "received_at": "2026-12-08T10:00:00Z",
            "note": "ok", "idempotency_key": "k1",
        }
        data.update(over)
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=1))
        with patch("accounts.views._resolve_settlement_customer",
                   return_value=(3, None)), patch(
                "accounts.models.Customer", _customer_mock()), patch(
                "accounts.wallet_service.record_cash_topup",
                side_effect=RuntimeError("reached-service")):
            try:
                resp = AdminCashTopupView().post(req)
            except RuntimeError:
                return None
        return resp

    def _settle(self, **over):
        data = {
            "tenant_id": 2, "amount": "10.00",
            "reference": "STL-1", "note": "ok",
            "idempotency_key": "k1",
        }
        data.update(over)
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=1))
        with patch("accounts.views._resolve_settlement_customer",
                   return_value=(3, None)), patch(
                "accounts.models.Customer", _customer_mock()), patch(
                "accounts.wallet_service.settle_partner_commission",
                side_effect=RuntimeError("reached-service")):
            try:
                resp = AdminSettleCommissionView().post(req)
            except RuntimeError:
                return None
        return resp

    def test_topup_padded_text_refused(self):
        for over in ({"receipt_reference": " CASH-1"},
                     {"receipt_reference": "CASH-1 "},
                     {"note": " ok"},
                     {"note": "ok\t"},
                     {"idempotency_key": " k1"},
                     {"idempotency_key": "k1 "}):
            with self.subTest(over=over):
                resp = self._topup(**over)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_settle_padded_text_refused(self):
        for over in ({"reference": " STL-1"},
                     {"reference": "STL-1\n"},
                     {"note": " ok"},
                     {"idempotency_key": " k1"},
                     {"idempotency_key": "k1 "}):
            with self.subTest(over=over):
                resp = self._settle(**over)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_text_proceeds_past_belts(self):
        self.assertIsNone(self._topup())
        self.assertIsNone(self._settle())
        # Absent note/key keep the server-fingerprint lane.
        self.assertIsNone(self._topup(
            note=None, idempotency_key=None))
        self.assertIsNone(self._settle(
            note=None, idempotency_key=None))
