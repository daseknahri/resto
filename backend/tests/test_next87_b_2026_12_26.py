"""Kepoli next87 Track B: money-door note/reference truncation.

Residual (next86 B): the admin money doors refused non-string
note/reference but still truncated overlong text to the column
cap (note [:200], reference [:100]/[:120], receipt_reference
[:120]). Reference is not a mere label on three doors: it is
part of the server idempotency fingerprint (settle, driver
payout) and the receipt uniqueness lane (cash topup), so
distinct references sharing the truncated prefix collapsed
into one replay/duplicate lane; notes stored as text the
admin never typed. Wallet-service settle/reverse entries had
the same truncation for non-view callers (and crashed on a
non-string note). Overlong is a hard 400 bad_<field> (service:
WalletError) before any lookup/movement now; text that fits,
empty and absent are unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from accounts.views import (
    AdminCashTopupView,
    AdminCustomerCreditView,
    AdminDriverEarningsView,
    AdminFundTenantView,
    AdminSettleCommissionView,
    AdminWalletBonusView,
)


class _BeltCase(SimpleTestCase):
    def assertBelt(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code)

    def assertNotBelt(self, resp, code):
        self.assertNotEqual(resp.data.get("code"), code, resp.data)


def _req(data):
    return SimpleNamespace(data=data, user=SimpleNamespace(id=5))


class Next87BBonusTests(_BeltCase):
    def _post(self, data):
        with patch("accounts.wallet_service"
                   ".wallet_real_money_enabled",
                   return_value=True):
            return AdminWalletBonusView().post(_req(data))

    def test_note_overlong_refused(self):
        resp = self._post({"amount": "10",
                           "customer_ids": [1],
                           "note": "n" * 201})
        self.assertBelt(resp, "bad_note")

    def test_note_fitting_proceeds(self):
        resp = self._post({"amount": "10", "note": "n" * 200})
        self.assertNotBelt(resp, "bad_note")
        self.assertIn("customer_ids", resp.data.get("detail", ""))


class Next87BFundTests(_BeltCase):
    def _post(self, data):
        return AdminFundTenantView().post(_req(data))

    def test_note_reference_overlong_refused(self):
        resp = self._post({"tenant_id": 1, "reference": "r1",
                           "note": "n" * 201})
        self.assertBelt(resp, "bad_note")
        resp = self._post({"tenant_id": 1,
                           "reference": "r" * 121})
        self.assertBelt(resp, "bad_reference")

    def test_fitting_proceeds(self):
        resp = self._post({"tenant_id": 1,
                           "reference": "r" * 120,
                           "note": "n" * 200})
        self.assertNotBelt(resp, "bad_note")
        self.assertNotBelt(resp, "bad_reference")
        self.assertIn("amount", resp.data.get("detail", ""))


class Next87BCashTopupTests(_BeltCase):
    def _post(self, data):
        payload = {"tenant_id": 1, "customer_id": 42,
                   "amount": "10"}
        payload.update(data)
        with patch("accounts.views"
                   "._resolve_settlement_customer",
                   return_value=(42, None)), \
                patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.exists \
                .return_value = False
            return AdminCashTopupView().post(_req(payload))

    def test_receipt_reference_overlong_refused(self):
        resp = self._post({"receipt_reference": "r" * 121})
        self.assertBelt(resp, "bad_receipt_reference")

    def test_note_overlong_refused(self):
        resp = self._post({
            "receipt_reference": "r1",
            "received_at": "2026-12-26T10:00:00+00:00",
            "note": "n" * 201})
        self.assertBelt(resp, "bad_note")

    def test_fitting_proceeds(self):
        resp = self._post({"receipt_reference": "r" * 120})
        self.assertNotBelt(resp, "bad_receipt_reference")
        self.assertIn("received_at",
                      resp.data.get("detail", ""))


class Next87BSettleTests(_BeltCase):
    def _post(self, data):
        payload = {"tenant_id": 1, "customer_id": 42}
        payload.update(data)
        with patch("accounts.views"
                   "._resolve_settlement_customer",
                   return_value=(42, None)), \
                patch("accounts.models.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.exists \
                .return_value = False
            mock_cust.DoesNotExist = type(
                "DoesNotExist", (Exception,), {})
            return AdminSettleCommissionView().post(_req(payload))

    def test_reference_note_overlong_refused(self):
        resp = self._post({"reference": "r" * 101})
        self.assertBelt(resp, "bad_reference")
        resp = self._post({"reference": "r1",
                           "note": "n" * 201})
        self.assertBelt(resp, "bad_note")

    def test_fitting_proceeds(self):
        from accounts.wallet_service import WalletError
        with patch("accounts.wallet_service"
                   ".settle_partner_commission",
                   side_effect=WalletError("boom-n87")):
            resp = self._post({"reference": "r" * 100,
                               "note": "n" * 200})
        self.assertNotBelt(resp, "bad_reference")
        self.assertNotBelt(resp, "bad_note")
        self.assertIn("boom-n87", resp.data.get("detail", ""))


class Next87BCreditTests(_BeltCase):
    def test_note_overlong_refused(self):
        resp = AdminCustomerCreditView().post(
            _req({"amount": "10", "note": "n" * 201}), 42)
        self.assertBelt(resp, "bad_note")

    def test_note_fitting_proceeds(self):
        resp = AdminCustomerCreditView().post(
            _req({"amount": "10", "note": "n" * 200,
                  "idempotency_key": "k" * 200}), 42)
        self.assertBelt(resp, "bad_idempotency_key")


class Next87BDriverPayoutTests(_BeltCase):
    def _post(self, data):
        with patch.object(AdminDriverEarningsView, "_check",
                          return_value=True), \
                patch("accounts.views.Customer") as mock_cust:
            mock_cust.objects.filter.return_value.exists \
                .return_value = False
            return AdminDriverEarningsView().post(
                _req(data), 42)

    def test_note_reference_overlong_refused(self):
        resp = self._post({"amount": "10", "note": "n" * 201})
        self.assertBelt(resp, "bad_note")
        resp = self._post({"amount": "10",
                           "reference": "r" * 121})
        self.assertBelt(resp, "bad_reference")

    def test_fitting_proceeds(self):
        resp = self._post({"amount": "10", "note": "n" * 200,
                           "reference": "r" * 120})
        self.assertEqual(resp.status_code, 404, resp.data)


class Next87BServiceEntryTests(TransactionTestCase):
    def test_settle_reference_note_overlong_refused(self):
        from accounts.wallet_service import (
            WalletError, settle_partner_commission)
        for kwargs, needle in (
                ({"reference": "r" * 101}, "reference"),
                ({"reference": "r1", "note": "n" * 201}, "note"),
                ({"reference": "r1", "note": 123}, "note")):
            with self.subTest(kwargs=repr(kwargs)[:30]):
                with self.assertRaises(WalletError) as ctx:
                    settle_partner_commission(
                        1, 3, customer_id=42, amount="10.00",
                        idempotency_key="n87-ok", **kwargs)
                self.assertIn(needle, str(ctx.exception))

    def test_reverse_reference_note_overlong_refused(self):
        from accounts.wallet_service import (
            WalletError, reverse_partner_settlement)
        for kwargs, needle in (
                ({"reference": "r" * 101}, "reference"),
                ({"reference": "r1", "note": "n" * 201}, "note"),
                ({"reference": "r1", "note": 123}, "note")):
            with self.subTest(kwargs=repr(kwargs)[:30]):
                with self.assertRaises(WalletError) as ctx:
                    reverse_partner_settlement(
                        1, 3, customer_id=42, amount="10.00",
                        idempotency_key="n87-ok", **kwargs)
                self.assertIn(needle, str(ctx.exception))

    def test_fitting_passes_entry_belt(self):
        from accounts.models import Customer
        from accounts.wallet_service import (
            WalletError, settle_partner_commission)
        with self.assertRaises(
                (WalletError, Customer.DoesNotExist)) as ctx:
            settle_partner_commission(
                1, 3, customer_id=424242, amount="10.00",
                idempotency_key="n87-fit",
                reference="r" * 100, note="n" * 200)
        self.assertNotIn("reference", str(ctx.exception))
        self.assertNotIn("note", str(ctx.exception))
