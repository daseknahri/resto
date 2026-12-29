"""Kepoli next121 Track C: driver/payout/P1.

Fresh family verified on base: C0/DEL/C1 controls refuse at
the payout/hand-in text, admin cash-topup/settle/reverse
text (view + wallet service) and manual-assign
override_reason lanes (next118-120), but invisible format /
bidi controls -- U+202A-202E, U+2066-2069, U+2060-2064,
U+200B, U+2028/2029, U+FEFF -- stored verbatim at the
money/audit boundary, breaking the reconciliation identity
and spoofing the displayed reference/note/reason while
looking identical to the plain text. Those now refuse like
C0/DEL/C1 at all 9 driver/payout sites (cash/driver/
delivery/wallet services + topup/settle view doors).
Legitimate script marks keep their pinned lanes: ZWNJ/ZWJ
(U+200C/200D) and LRM/RLM/ALM are NOT refused; exact
non-ASCII text and replay lanes unchanged. Wallet OFF.
"""
import itertools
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


class Next121CCashTopupServiceTests(TransactionTestCase):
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

    def test_invisible_topup_text_refused(self):
        for over in (
                {"receipt_reference": "CASH\u202e-1"},
                {"receipt_reference": "CASH\u2066-1"},
                {"note": "o\ufeffk"},
                {"note": "o\u202ek"},
                {"idempotency_key": "cashtopup:2:3:k\u202e1"},
                {"idempotency_key": "cashtopup:2:3:k\u20661"},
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


class Next121CSettleReverseServiceTests(TransactionTestCase):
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

    def test_invisible_settle_text_refused(self):
        for over in (
                {"reference": "STL\u202e-1"},
                {"note": "o\u2066k"},
                {"idempotency_key": "k\u202e1"},
        ):
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    self._settle(**over)

    def test_invisible_reverse_text_refused(self):
        for over in (
                {"reference": "REV\u2066-1"},
                {"note": "o\ufeffk"},
                {"idempotency_key": "r\u202e1"},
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


class Next121CViewTests(TransactionTestCase):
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

    def test_invisible_topup_view_text_refused(self):
        for over in ({"receipt_reference": "CASH\u202e-1"},
                     {"note": "o\u2066k"},
                     {"idempotency_key": "k\u202e1"}):
            with self.subTest(over=repr(over)):
                resp = self._topup(**over)
                self.assertIsNotNone(resp)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_invisible_settle_view_text_refused(self):
        for over in ({"reference": "STL\u2066-1"},
                     {"note": "o\ufeffk"},
                     {"idempotency_key": "k\u202e1"}):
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


_phone_seq = itertools.count(600121010)
_ordn_seq = itertools.count(1)


class Next121CPayoutTextTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N121-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_invisible_payout_text_refused_before_row_or_debit(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        cases = (
            {"reference": "TRF\u202e123"},
            {"reference": "TRF\u2066123"},
            {"note": "paid\ufeffcash"},
            {"note": "paid\u202ecash"},
            {"idempotency_key": "key\u202e1"},
            {"idempotency_key": "key\u20661"},
        )
        for over in cases:
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "10.00", **over)
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_invisible_handin_text_refused_at_entry(self):
        from accounts.cash_service import (
            CashHandInError, initiate_handin)

        for over, code in (
                ({"note": "cash\u202eheld"}, "bad_note"),
                ({"note": "cash\u2066held"}, "bad_note"),
                ({"idempotency_key": "key\ufeff1"},
                 "bad_idempotency_key"),
                ({"idempotency_key": "key\u202e1"},
                 "bad_idempotency_key")):
            with self.subTest(over=repr(over)):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(1, "10.00", tenant_id=1, **over)
                self.assertEqual(cm.exception.code, code)

    def test_exact_non_ascii_text_still_settles(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", reference="TRF-café-123",
            note="paid\u200d cash café", idempotency_key="n121c-exact")
        self.assertEqual(payout.reference, "TRF-café-123")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))


class Next121CManualAssignOverrideReasonTests(TransactionTestCase):
    def test_invisible_override_reason_refused_before_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for bad in ("known\u202edriver", "known\u2066driver",
                    "known\ufeffdriver", "known\u200bdriver",
                    "known\u2028driver"):
            with self.subTest(reason=repr(bad)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role="admin",
                        override_reason=bad)
                self.assertEqual(cm.exception.code,
                                 "bad_override_reason")

    def test_plain_override_reason_still_reaches_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for good in ("known driver, called him",
                     "السائق\u200d معروف", "", None):
            with self.subTest(reason=repr(good)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role="admin",
                        override_reason=good)
                self.assertEqual(cm.exception.code, "not_found")
