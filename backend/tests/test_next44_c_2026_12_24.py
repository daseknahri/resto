"""Kepoli next44 Track C: wallet-transfer strict after gate.

Carried (next43 residual): the P2P wallet transfer str()-coerced
recipient_phone / note / idempotency_key and truncated note (200)
and the namespaced key (120, a collision lane) -- but only AFTER
the WALLET_P2P_ENABLED gate, which stays first: while P2P is OFF a
clean and a garbage body alike stop at the gate with 403, nothing
enabled. With the flags on (test override only), garbage refuses
bad_<key> before any lookup or money movement and a clean transfer
still works; the service lane refuses the same garbage.
"""
from decimal import Decimal

from django.core.cache import cache
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate


class Next44CTests(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        from accounts.models import Customer

        self.factory = APIRequestFactory()
        self.sender = Customer.objects.create(
            phone="+212612440001", phone_verified=True,
            wallet_balance=Decimal("100.00"))
        self.recipient = Customer.objects.create(
            phone="+212612440002", phone_verified=True,
            wallet_balance=Decimal("0.00"))

    def _post(self, data):
        from accounts.views import CustomerWalletTransferView

        req = self.factory.post(
            "/api/customer/wallet/transfer/", data, format="json")
        req.session = {"customer_id": self.sender.id}
        force_authenticate(req, user=self.sender)
        return CustomerWalletTransferView.as_view()(req)

    def test_gate_first_p2p_off_clean_and_garbage_403(self):
        with override_settings(WALLET_P2P_ENABLED=False,
                               WALLET_PARTNER_P2P_ENABLED=False,
                               WALLET_REAL_MONEY_ENABLED=False):
            for data in ({"recipient_phone": self.recipient.phone,
                          "amount": "10.00"},
                         {"recipient_phone": [self.recipient.phone],
                          "amount": "10.00", "note": ["x"],
                          "idempotency_key": ["k"]},
                         ["not", "object"]):
                with self.subTest(data=data):
                    resp = self._post(data)
                    self.assertEqual(resp.status_code, 403, resp.data)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, Decimal("100.00"))

    @override_settings(WALLET_P2P_ENABLED=True,
                       WALLET_REAL_MONEY_ENABLED=True)
    def test_transfer_strict_after_gate(self):
        from accounts.models import WalletTransaction

        clean = {"recipient_phone": self.recipient.phone,
                 "amount": "10.00", "note": "Thanks",
                 "idempotency_key": "n44c-transfer"}
        cases = [
            ({**clean, "recipient_phone": [self.recipient.phone]},
             "bad_recipient_phone"),
            ({**clean, "recipient_phone": 212612440002},
             "bad_recipient_phone"),
            ({**clean, "recipient_phone": True},
             "bad_recipient_phone"),
            ({**clean, "note": ["x"]}, "bad_note"),
            ({**clean, "note": 123}, "bad_note"),
            ({**clean, "note": "x" * 201}, "bad_note"),
            ({**clean, "idempotency_key": ["k"]},
             "bad_idempotency_key"),
            ({**clean, "idempotency_key": 123},
             "bad_idempotency_key"),
            # Namespaced key would truncate at 120 (collision lane).
            ({**clean, "idempotency_key": "k" * 200},
             "bad_idempotency_key"),
        ]
        for data, code in cases:
            with self.subTest(code=code, data=data):
                resp = self._post(data)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = self._post(["not", "object"])
        self.assertEqual(resp.status_code, 400, resp.data)
        # Heavy34 union: heavy31-D object-only parser refuses a
        # non-object body globally as invalid_body before the
        # handler (bad_body was the next-chain view-level code).
        self.assertEqual(resp.data.get("code"), "invalid_body")
        self.assertEqual(WalletTransaction.objects.count(), 0)
        self.sender.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, Decimal("100.00"))
        # Clean body still transfers; replay with same key is duplicate.
        resp = self._post(clean)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertFalse(resp.data.get("duplicate"))
        resp = self._post(clean)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertTrue(resp.data.get("duplicate"))
        self.sender.refresh_from_db()
        self.recipient.refresh_from_db()
        self.assertEqual(self.sender.wallet_balance, Decimal("90.00"))
        self.assertEqual(self.recipient.wallet_balance, Decimal("10.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=True)
    def test_transfer_service_strict(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletError, transfer_between_customers)

        cases = [
            {"note": ["x"]},
            {"note": 123},
            {"note": "x" * 201},
            {"idempotency_key": ["k"]},
            {"idempotency_key": 123},
            {"idempotency_key": "k" * 118},
        ]
        for override in cases:
            kwargs = {"note": "Thanks",
                      "idempotency_key": "n44c-svc"}
            kwargs.update(override)
            with self.subTest(override=override):
                with self.assertRaises(WalletError):
                    transfer_between_customers(
                        self.sender.id, self.recipient.id, "10.00",
                        **kwargs)
        self.assertEqual(WalletTransaction.objects.count(), 0)
        out_tx, _in_tx = transfer_between_customers(
            self.sender.id, self.recipient.id, "10.00",
            note="Thanks", idempotency_key="n44c-svc-clean")
        self.assertEqual(out_tx.note, "Thanks")
