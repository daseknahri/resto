"""Kepoli next93 Track C: wallet-transfer amount + cash-topup
service text belts.

Residual (next92 C): admin cash-topup / wallet-transfer
amount lanes unswept. Verified: cash-topup amount and
settle_up_to already strict at the view (_strict_money_value)
and _money at the service; transfer amount already _money at
the service. Fresh same doors: transfer amount reached the
recipient lookup and the server fingerprint raw, so garbage
answered 404 for an unknown recipient and a no-key retry in
a different representation (10.0 vs "10.00") minted a
distinct fingerprint lane. Plain exact money only now,
belted before lookup, fingerprint/service on the belted
Decimal. Fresh service lane: record_cash_topup
receipt_reference non-string crashed .strip(), note was
truncated [:200], the cash:<reference> ledger label was
truncated [:100] (distinct long references sharing a prefix
collapsed), and idempotency_key was unbounded/non-string
for non-view callers. Refused at entry; long references
hash to a distinct bounded label. Wallet OFF.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase, override_settings

from django.utils import timezone

from accounts.views import CustomerWalletTransferView
from accounts.wallet_service import WalletError, record_cash_topup


@override_settings(WALLET_P2P_ENABLED=True)
class Next93CTransferAmountTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data)
        sender = SimpleNamespace(id=7)
        recipient = SimpleNamespace(id=8)
        out_tx = SimpleNamespace(amount=Decimal("10.00"),
                                 balance_after=Decimal("90.00"))

        class FakeCustomer:
            class DoesNotExist(Exception):
                pass

            class MultipleObjectsReturned(Exception):
                pass

            objects = MagicMock()
            objects.get.return_value = recipient

        with patch("accounts.views.customer_or_none",
                   return_value=sender), \
                patch("accounts.views.Customer", FakeCustomer), \
                patch("accounts.wallet_service."
                      "transfer_between_customers",
                      return_value=(out_tx, None)) as mock_tx:
            resp = CustomerWalletTransferView().post(req)
            return resp, mock_tx, FakeCustomer

    def test_amount_garbage_refused_before_lookup(self):
        for value in ("1_0", "1e1", "١٠", "10.005", 10.005,
                      True, ["10"], {"a": 10}, None, "0",
                      "-5"):
            with self.subTest(value=repr(value)):
                resp, mock_tx, fake = self._post(
                    {"recipient_phone": "+212612345678",
                     "amount": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_amount")
                fake.objects.get.assert_not_called()
                mock_tx.assert_not_called()

    def test_amount_representations_one_fingerprint(self):
        keys = set()
        for value in (10, 10.0, "10", "10.00"):
            with self.subTest(value=repr(value)):
                resp, mock_tx, _fake = self._post(
                    {"recipient_phone": "+212612345678",
                     "amount": value})
                self.assertEqual(resp.status_code, 200, resp.data)
                args, kwargs = mock_tx.call_args
                self.assertEqual(args[2], Decimal("10.00"))
                keys.add(kwargs["idempotency_key"])
        self.assertEqual(len(keys), 1, keys)


class Next93CCashTopupServiceTests(TransactionTestCase):
    def _call(self, **over):
        kwargs = dict(
            admin_user_id=1, tenant_id=2, customer_id=3,
            amount="100.00", receipt_reference="CASH-1",
            received_at=timezone.now(), note="ok",
            idempotency_key="cashtopup:2:3:k1")
        kwargs.update(over)
        return record_cash_topup(**kwargs)

    def test_amount_respelled_refused(self):
        for value in ("1_0", "1e2", "10.005", True, ["100"]):
            with self.subTest(value=repr(value)):
                with self.assertRaises(WalletError):
                    self._call(amount=value)

    def test_text_garbage_refused(self):
        for over in ({"receipt_reference": 123},
                     {"receipt_reference": ["CASH-1"]},
                     {"receipt_reference": "R" * 121},
                     {"receipt_reference": "  "},
                     {"note": ["ok"]},
                     {"note": "n" * 201},
                     {"idempotency_key": 123},
                     {"idempotency_key": "k" * 121},
                     {"idempotency_key": ""}):
            with self.subTest(over=repr(over)[:50]):
                with self.assertRaises(WalletError):
                    self._call(**over)

    def test_fitting_proceeds_past_belts(self):
        # Fitting values pass the entry belts and reach the
        # tenant lookup, which fails here (no such tenant in
        # the throwaway DB) -- never a WalletError belt.
        with self.assertRaises(Exception) as ctx:
            self._call(receipt_reference="R" * 120,
                       note="n" * 200)
        self.assertNotIsInstance(ctx.exception, WalletError)
