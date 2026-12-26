"""Kepoli next85 Track B: admin/loyalty idempotency truncation belt.

Fresh (next84 B residual): checkout/staff/owner/table-session keys
refuse overlong hard, but the admin money doors still truncated
the client key before lookup/store -- bonus namespaced [:109],
fund raw [:120] then namespaced past the column, cash-topup raw
[:80] then namespaced [:120], settle raw [:80] then service
namespaced [:120], admin-credit namespaced [:120], driver-payout
raw [:120], loyalty raw [:120] then namespaced past the column --
so distinct keys sharing the truncated prefix collapsed into one
replay lane on money doors. A key whose namespaced form would
exceed its column cap is a hard 400 bad_idempotency_key before
any lookup/create now, on all seven doors. Keys that fit
untruncated, empty and absent are unchanged. Wallet OFF.
"""
from contextlib import nullcontext
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test import SimpleTestCase

from accounts.views import (
    AdminCashTopupView,
    AdminCustomerCreditView,
    AdminDriverEarningsView,
    AdminFundTenantView,
    AdminSettleCommissionView,
    AdminWalletBonusView,
)
from menu.views import CustomerLoyaltyRedeemView


def _req(data):
    return SimpleNamespace(
        data=data, user=SimpleNamespace(id=5))


class _BeltCase(SimpleTestCase):
    def assertBelt(self, resp):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "bad_idempotency_key")

    def assertNotBelt(self, resp):
        self.assertNotEqual(resp.data.get("code"),
                            "bad_idempotency_key", resp.data)


class Next85BBonusTests(_BeltCase):
    # adminbonus:{key} capped at 109 -> key <= 98.
    def _post(self, key):
        data = {"amount": "10", "customer_ids": [1],
                "idempotency_key": key}
        with patch("accounts.wallet_service"
                   ".wallet_real_money_enabled", return_value=True), \
                patch("accounts.views.Customer") as mock_c, \
                patch("django.db.transaction.atomic",
                      return_value=nullcontext()):
            mock_c.objects.filter.return_value \
                .values_list.return_value = []
            return AdminWalletBonusView().post(_req(data))

    def test_overlong_refused(self):
        for key in ("k" * 99, "x" * 98 + "y"):
            with self.subTest(key=len(key)):
                self.assertBelt(self._post(key))

    def test_fitting_key_proceeds(self):
        self.assertNotBelt(self._post("k" * 98))


class Next85BFundTests(_BeltCase):
    # adminfund:3:{raw} <= 120 -> raw <= 108.
    def _post(self, key):
        data = {"tenant_id": 3, "amount": "10",
                "reference": "r1", "idempotency_key": key}
        tx = SimpleNamespace(amount=Decimal("10"),
                             balance_after=Decimal("10"))
        with patch("accounts.models.TenantFloatTransaction") \
                as mock_ft, \
                patch("accounts.wallet_service.credit_tenant_float",
                      return_value=tx) as mock_credit, \
                patch("accounts.views.log_admin_action"):
            mock_ft.objects.filter.return_value.exists \
                .return_value = False
            resp = AdminFundTenantView().post(_req(data))
        return resp, mock_credit

    def test_overlong_refused_before_credit(self):
        resp, mock_credit = self._post("k" * 109)
        self.assertBelt(resp)
        mock_credit.assert_not_called()

    def test_fitting_key_proceeds_untruncated(self):
        resp, mock_credit = self._post("k" * 108)
        self.assertNotBelt(resp)
        self.assertEqual(
            mock_credit.call_args.kwargs["idempotency_key"],
            "adminfund:3:" + "k" * 108)


class Next85BTopupTests(_BeltCase):
    # cashtopup:3:7:{raw} <= 120 -> raw <= 106.
    def _post(self, key):
        data = {"tenant_id": 3, "amount": "10",
                "receipt_reference": "r1",
                "received_at": "2026-12-07T14:30:00Z",
                "idempotency_key": key}
        result = {
            "receipt": SimpleNamespace(id=1, amount=Decimal("10")),
            "wallet_tx": SimpleNamespace(id=2),
            "duplicate": False,
            "settled_amount": Decimal("0"),
            "remaining_receivable": Decimal("0"),
        }
        with patch("accounts.views._resolve_settlement_customer",
                   return_value=(7, None)), \
                patch("accounts.models.Customer") as mock_c, \
                patch("accounts.models.PartnerCashReceipt") \
                as mock_r, \
                patch("accounts.wallet_service.record_cash_topup",
                      return_value=result) as mock_rec:
            mock_c.objects.filter.return_value.exists \
                .return_value = False
            mock_c.objects.get.return_value.wallet_balance = \
                Decimal("10")
            mock_r.objects.filter.return_value.exists \
                .return_value = False
            resp = AdminCashTopupView().post(_req(data))
        return resp, mock_rec

    def test_overlong_refused_before_record(self):
        for key in ("k" * 107, "x" * 80 + "y" * 27):
            with self.subTest(key=len(key)):
                resp, mock_rec = self._post(key)
                self.assertBelt(resp)
                mock_rec.assert_not_called()

    def test_fitting_key_proceeds_untruncated(self):
        resp, mock_rec = self._post("k" * 106)
        self.assertNotBelt(resp)
        self.assertEqual(
            mock_rec.call_args.kwargs["idempotency_key"],
            "cashtopup:3:7:" + "k" * 106)


class Next85BSettleTests(_BeltCase):
    # settle:3:{raw} + ":w" <= 120 -> raw <= 109.
    def _post(self, key):
        data = {"tenant_id": 3, "reference": "r1",
                "idempotency_key": key}
        with patch("accounts.views._resolve_settlement_customer",
                   return_value=(7, None)), \
                patch("accounts.models.Customer") as mock_c, \
                patch("accounts.wallet_service"
                      ".settle_partner_commission",
                      return_value=(None, None, False)) \
                as mock_settle, \
                patch("accounts.wallet_service"
                      ".unsettled_commission",
                      return_value=Decimal("0")):
            mock_c.objects.filter.return_value.exists \
                .return_value = False
            mock_c.objects.get.return_value.wallet_balance = \
                Decimal("10")
            resp = AdminSettleCommissionView().post(_req(data))
        return resp, mock_settle

    def test_overlong_refused_before_settle(self):
        resp, mock_settle = self._post("k" * 110)
        self.assertBelt(resp)
        mock_settle.assert_not_called()

    def test_fitting_key_proceeds_untruncated(self):
        resp, mock_settle = self._post("k" * 109)
        self.assertNotBelt(resp)
        self.assertEqual(
            mock_settle.call_args.kwargs["idempotency_key"],
            "k" * 109)


class Next85BCreditTests(_BeltCase):
    # admincredit:7:{raw} <= 120 -> raw <= 106.
    def _post(self, key):
        data = {"amount": "10", "idempotency_key": key}
        tx = SimpleNamespace(amount=Decimal("10"),
                             balance_after=Decimal("10"))
        with patch("accounts.models.WalletTransaction") as mock_w, \
                patch("accounts.views.Customer") as mock_c, \
                patch("accounts.wallet_service.credit_wallet",
                      return_value=tx) as mock_credit, \
                patch("accounts.views.log_admin_action"):
            mock_w.objects.filter.return_value.exists \
                .return_value = False
            mock_c.objects.filter.return_value.exists \
                .return_value = False
            resp = AdminCustomerCreditView().post(_req(data), 7)
        return resp, mock_credit

    def test_overlong_refused_before_credit(self):
        resp, mock_credit = self._post("k" * 107)
        self.assertBelt(resp)
        mock_credit.assert_not_called()

    def test_fitting_key_proceeds_untruncated(self):
        resp, mock_credit = self._post("k" * 106)
        self.assertNotBelt(resp)
        self.assertEqual(
            mock_credit.call_args.kwargs["idempotency_key"],
            "admincredit:7:" + "k" * 106)


class Next85BPayoutTests(_BeltCase):
    # DriverPayout key column 120 -> raw <= 120.
    def _post(self, key):
        data = {"amount": "10", "method": "cash",
                "reference": "r1", "idempotency_key": key}
        summary = {"owed": Decimal("0"), "paid": Decimal("10"),
                   "wallet_balance": Decimal("0"),
                   "ledger_owed": Decimal("0"),
                   "cashout_total": Decimal("10")}
        payout = SimpleNamespace(id=1, amount=Decimal("10"))
        with patch.object(AdminDriverEarningsView, "_check",
                          return_value=True), \
                patch("accounts.views.Customer") as mock_c, \
                patch("accounts.models.DriverPayout") as mock_p, \
                patch("accounts.driver_service"
                      ".record_driver_payout",
                      return_value=payout) as mock_rec, \
                patch("accounts.driver_service"
                      ".driver_earnings_summary",
                      return_value=summary), \
                patch("accounts.views.log_admin_action"):
            mock_c.objects.filter.return_value.exists \
                .return_value = True
            mock_p.objects.filter.return_value.exists \
                .return_value = False
            resp = AdminDriverEarningsView().post(_req(data), 7)
        return resp, mock_rec

    def test_overlong_refused_before_payout(self):
        resp, mock_rec = self._post("k" * 121)
        self.assertBelt(resp)
        mock_rec.assert_not_called()

    def test_fitting_key_proceeds_untruncated(self):
        resp, mock_rec = self._post("k" * 120)
        self.assertNotBelt(resp)
        self.assertEqual(
            mock_rec.call_args.kwargs["idempotency_key"],
            "k" * 120)


class Next85BLoyaltyTests(_BeltCase):
    # loyalty:{schema}:{raw} <= 120.
    def _cap(self):
        return 120 - len(f"loyalty:{connection.schema_name}:")

    def _post(self, key):
        data = {"points": 100, "idempotency_key": key}
        customer = SimpleNamespace(
            id=9, phone_verified=True, loyalty_points=1000,
            wallet_balance=Decimal("0"))
        cfg = SimpleNamespace(redeem_threshold=100)
        with patch("menu.views.customer_or_none",
                   return_value=customer), \
                patch("menu.views.LoyaltyConfig") as mock_cfg, \
                patch("accounts.models.WalletTransaction") \
                as mock_w, \
                patch("accounts.wallet_service"
                      ".wallet_real_money_enabled",
                      return_value=False):
            mock_cfg.objects.filter.return_value.first \
                .return_value = cfg
            mock_w.objects.filter.return_value.first \
                .return_value = None
            mock_w.Type.LOYALTY = "loyalty"
            return CustomerLoyaltyRedeemView().post(_req(data))

    def test_overlong_and_nonstring_refused(self):
        for key in ("k" * (self._cap() + 1), 123, ["k"]):
            with self.subTest(key=repr(key)[:30]):
                self.assertBelt(self._post(key))

    def test_fitting_key_proceeds(self):
        # Reaches the wallet licence gate -- not refused at belt.
        resp = self._post("k" * self._cap())
        self.assertNotBelt(resp)
        self.assertEqual(resp.data.get("code"),
                         "wallet_real_money_disabled")
