"""Kepoli next86 Track B: owner/drawer idempotency truncation belt.

Fresh (next85 B residual + hunt): admin/loyalty keys refuse
overlong hard, but the owner wallet charge and owner wallet
topup doors still truncated the client key to [:120] and then
namespaced it past the 120-char column (ownercharge:{schema}: /
ownertopup:{schema}:), the drawer transaction door truncated
its cache dedup key to [:128], and the wallet-service settle /
settle-reversal entries truncated their namespaced keys to
[:120] for non-view callers -- distinct keys sharing the
truncated prefix collapsed into one replay lane on money doors.
A key whose namespaced form would exceed its cap is a hard 400
bad_idempotency_key (service: WalletError) before any
lookup/create now. Keys that fit untruncated, empty and absent
are unchanged. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

from menu.views import (
    DrawerTransactionView,
    OwnerWalletChargeView,
    OwnerWalletTopupView,
)


class _BeltCase(SimpleTestCase):
    def assertBelt(self, resp):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "bad_idempotency_key")

    def assertNotBelt(self, resp):
        self.assertNotEqual(resp.data.get("code"),
                            "bad_idempotency_key", resp.data)


class Next86BOwnerChargeTests(_BeltCase):
    # ownercharge:demo:{raw} <= 120 -> raw <= 103.
    def _post(self, key):
        data = {"token": "t", "amount": "10",
                "idempotency_key": key}
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3, schema_name="demo"))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True):
            return OwnerWalletChargeView().post(req)

    def test_overlong_refused(self):
        for key in ("k" * 104, "x" * 120 + "y"):
            with self.subTest(key=len(key)):
                self.assertBelt(self._post(key))

    def test_fitting_key_proceeds(self):
        # Reaches the pay-token check, not the belt.
        self.assertNotBelt(self._post("k" * 103))


class Next86BOwnerTopupTests(_BeltCase):
    # ownertopup:demo:{raw} <= 120 -> raw <= 104.
    def _post(self, key):
        data = {"amount": "10", "idempotency_key": key}
        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=SimpleNamespace(id=3, schema_name="demo"))
        with patch("accounts.wallet_service"
                   ".resolve_partner_customer",
                   return_value=None):
            return OwnerWalletTopupView().post(req)

    def test_overlong_refused(self):
        for key in ("k" * 105, "x" * 120 + "y"):
            with self.subTest(key=len(key)):
                self.assertBelt(self._post(key))

    def test_fitting_key_proceeds(self):
        # Reaches the linked-partner check, not the belt.
        self.assertNotBelt(self._post("k" * 104))


class Next86BDrawerTests(_BeltCase):
    # Raw cache dedup key capped at 128.
    def _post(self, key):
        data = {"kind": "pay_in", "amount": "10",
                "reason": "float", "idempotency_key": key}
        req = SimpleNamespace(data=data,
                              user=SimpleNamespace(id=5))
        with patch("menu.views.DrawerSession") as mock_ds, \
                patch("menu.views.DrawerTransaction") as mock_dt:
            mock_ds.objects.filter.return_value \
                .order_by.return_value.first.return_value = None
            mock_ds.Status.OPEN = "open"
            # Union 28 Dec: heavy durable drawer replay lookup runs
            # before the open-session check.
            mock_dt.objects.filter.return_value \
                .first.return_value = None
            mock_dt.Kind.PAY_IN = "pay_in"
            mock_dt.Kind.PAY_OUT = "pay_out"
            return DrawerTransactionView().post(req)

    def test_overlong_refused(self):
        for key in ("k" * 129, "x" * 128 + "y"):
            with self.subTest(key=len(key)):
                self.assertBelt(self._post(key))

    def test_fitting_key_proceeds(self):
        # Reaches the open-session check (404), not the belt.
        resp = self._post("k" * 128)
        self.assertNotBelt(resp)
        self.assertEqual(resp.status_code, 404, resp.data)


class Next86BSettleServiceTests(TransactionTestCase):
    # settle:3:{raw} + ":w" <= 120 -> raw <= 109.
    # settle-rev:3:{raw} + ":w" <= 120 -> raw <= 105.
    def test_settle_overlong_key_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, settle_partner_commission)
        for key in ("k" * 110, 123, ["k"]):
            with self.subTest(key=repr(key)[:20]):
                with self.assertRaises(WalletError) as ctx:
                    settle_partner_commission(
                        1, 3, customer_id=42, amount="10.00",
                        idempotency_key=key, reference="n86")
                self.assertIn("idempotency", str(ctx.exception))

    def test_reverse_overlong_key_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, reverse_partner_settlement)
        for key in ("k" * 106, 123):
            with self.subTest(key=repr(key)[:20]):
                with self.assertRaises(WalletError) as ctx:
                    reverse_partner_settlement(
                        1, 3, customer_id=42, amount="10.00",
                        idempotency_key=key, reference="n86")
                self.assertIn("idempotency", str(ctx.exception))

    def test_non_string_reference_refused_at_entry(self):
        from accounts.wallet_service import (
            WalletError, settle_partner_commission)
        with self.assertRaises(WalletError) as ctx:
            settle_partner_commission(
                1, 3, customer_id=42, amount="10.00",
                idempotency_key="n86-ok", reference=123)
        self.assertIn("reference", str(ctx.exception))

    def test_fitting_key_passes_entry_belt(self):
        # Fitting key reaches the customer lookup, never the
        # idempotency belt.
        from accounts.models import Customer
        from accounts.wallet_service import (
            WalletError, settle_partner_commission)
        with self.assertRaises(
                (WalletError, Customer.DoesNotExist)) as ctx:
            settle_partner_commission(
                1, 3, customer_id=424242, amount="10.00",
                idempotency_key="k" * 109, reference="n86")
        self.assertNotIn("idempotency", str(ctx.exception))
