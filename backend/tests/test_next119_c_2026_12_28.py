"""Kepoli next119 Track C: driver/payout/P1.

Fresh sibling verified on base: payout/hand-in text C1
controls refused at entry (next118), but the admin
cash-topup / settle-commission / reverse-settlement text
lanes (next98/99 exact-text belts, view + wallet service)
still judged C0/DEL only -- a C1 control (\\x80-\\x9f) in
receipt_reference/reference/note/idempotency_key stored
verbatim at the money boundary, breaking the reconciliation
identity like the newline next98 closed. C1 controls now
refuse at both doors; exact non-ASCII text and the replay
lanes keep their pinned shapes. Wallet OFF.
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
    reverse_partner_settlement,
    settle_partner_commission,
)


class Next119CCashTopupServiceTests(TransactionTestCase):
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
            receipt_reference=kwargs["receipt_reference"],
            received_at=self.received, note=kwargs["note"],
            received_by_user_id=1,
            wallet_transaction_id=None,
            settled_amount=Decimal("60.00"))
        fake = MagicMock()
        fake.objects.filter.return_value.first.return_value = existing
        with patch("accounts.models.PartnerCashReceipt", fake), \
                patch("accounts.wallet_service.unsettled_commission",
                      return_value=Decimal("0.00")):
            return record_cash_topup(**kwargs)

    def test_c1_topup_text_refused(self):
        for over in (
                {"receipt_reference": "CASH\x80-1"},
                {"receipt_reference": "CASH\x9f-1"},
                {"note": "o\x85k"},
                {"note": "o\x80k"},
                {"idempotency_key": "cashtopup:2:3:k\x801"},
                {"idempotency_key": "cashtopup:2:3:k\x9f1"},
        ):
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    self._replay(**over)

    def test_exact_topup_replay_still_duplicate(self):
        result = self._replay(settle_up_to="100.00")
        self.assertTrue(result["duplicate"])
        self.assertEqual(result["receipt"].id, 9)


def _existing(reference, note="ok", amount="50.00", actor=1):
    return SimpleNamespace(
        id=7, reference=reference, note=note,
        amount=Decimal(amount), actor_user_id=actor)


class Next119CSettleReverseServiceTests(TransactionTestCase):
    def _settle(self, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="k1", reference="STL-1", note="ok")
        kwargs.update(over)
        wallet_tx = SimpleNamespace(customer_id=3)
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=_existing(
                    f"settlement:{kwargs['reference']}",
                    note=kwargs["note"])), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return settle_partner_commission(1, 2, **kwargs)

    def _reverse(self, **over):
        kwargs = dict(
            customer_id=3, amount="50.00",
            idempotency_key="r1", reference="REV-1", note="ok")
        kwargs.update(over)
        wallet_tx = SimpleNamespace(customer_id=3)
        with patch(
                "accounts.wallet_service."
                "_find_idempotent_platform",
                return_value=_existing(
                    f"settlement-rev:{kwargs['reference']}",
                    note=kwargs["note"])), patch(
                "accounts.wallet_service.WalletTransaction"
                ".objects") as wobjs:
            wobjs.filter.return_value.first.return_value = wallet_tx
            return reverse_partner_settlement(1, 2, **kwargs)

    def test_c1_settle_text_refused(self):
        for over in (
                {"reference": "STL\x80-1"},
                {"note": "o\x9fk"},
                {"idempotency_key": "k\x801"},
        ):
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    self._settle(**over)

    def test_c1_reverse_text_refused(self):
        for over in (
                {"reference": "REV\x9f-1"},
                {"note": "o\x85k"},
                {"idempotency_key": "r\x801"},
        ):
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    self._reverse(**over)

    def test_exact_settle_reverse_replays_still_duplicate(self):
        _p, _w, duplicate = self._settle()
        self.assertTrue(duplicate)
        _p, _w, duplicate = self._reverse()
        self.assertTrue(duplicate)


def _customer_mock():
    customer = MagicMock()
    customer.DoesNotExist = type("DoesNotExist", (Exception,), {})
    customer.objects.filter.return_value.exists.return_value = False
    return customer


class Next119CViewTests(TransactionTestCase):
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

    def test_c1_topup_view_text_refused(self):
        for over in ({"receipt_reference": "CASH\x80-1"},
                     {"note": "o\x9fk"},
                     {"idempotency_key": "k\x801"}):
            with self.subTest(over=repr(over)):
                resp = self._topup(**over)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_c1_settle_view_text_refused(self):
        for over in ({"reference": "STL\x9f-1"},
                     {"note": "o\x85k"},
                     {"idempotency_key": "k\x801"}):
            with self.subTest(over=repr(over)):
                resp = self._settle(**over)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_exact_view_text_proceeds_past_belts(self):
        self.assertIsNone(self._topup(note="café ok"))
        self.assertIsNone(self._settle())
        self.assertIsNone(self._topup(
            note=None, idempotency_key=None))
        self.assertIsNone(self._settle(
            note=None, idempotency_key=None))
