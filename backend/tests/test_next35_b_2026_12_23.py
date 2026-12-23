"""Kepoli next35 Track B: admin money sub-cent sweep + settings strict.

Carried (next34 residual): other client-amount quantize lanes still
rounded sub-cent at the view before the wallet boundary -- the admin
fund-tenant / cash-topup / settle-commission / customer-credit /
bonus / voucher views quantize()d the raw amount first, so 10.015
became a 10.02 credit and the wallet service's sub-cent refusal
(next33) never saw the original value. They now refuse sub-cent /
non-finite as Invalid amount, like every other money lane.
Fresh: platform-settings PATCH quantize()d config values the same
way (driver_min_payout 10.015 stored as 10.02); 2dp config fields
now refuse sub-cent instead of inventing
the stored value. Wallet OFF (bonus/voucher gate patched only to
reach the amount parse in this proof; no real money moves).
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase


def _req(data):
    return SimpleNamespace(
        data=data, META={}, path="/api/admin/settings/",
        user=SimpleNamespace(id=1, is_authenticated=True))


class Next35BTests(TransactionTestCase):
    def test_admin_money_amounts_subcent_refused(self):
        from accounts.views import (
            AdminCustomerCreditView, AdminFundTenantView)

        for bad in ("10.015", "0.005", 10.015, True):
            with self.subTest(view="fund", amount=bad):
                resp = AdminFundTenantView().post(_req({
                    "tenant_id": 1, "amount": bad,
                    "reference": "cash-1"}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")
            with self.subTest(view="credit", amount=bad):
                resp = AdminCustomerCreditView().post(
                    _req({"amount": bad}), customer_id=1)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")

    @patch("accounts.wallet_service.wallet_real_money_enabled",
           return_value=True)
    def test_bonus_voucher_amounts_subcent_refused(self, _enabled):
        from accounts.models import WalletVoucher
        from accounts.views import (
            AdminWalletBonusView, AdminWalletVoucherView)

        for bad in ("10.015", True):
            with self.subTest(view="bonus", amount=bad):
                resp = AdminWalletBonusView().post(
                    _req({"amount": bad}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")
            with self.subTest(view="voucher", amount=bad):
                resp = AdminWalletVoucherView().post(
                    _req({"amount": bad}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"),
                                 "Invalid amount.")
        self.assertEqual(WalletVoucher.objects.count(), 0)

    def test_platform_settings_subcent_bool_refused(self):
        from accounts.models import PlatformConfig
        from accounts.views import AdminPlatformSettingsView

        cfg = PlatformConfig.get_solo()
        before = cfg.driver_min_payout
        for bad in ("10.015", True, [10]):
            with self.subTest(value=bad):
                resp = AdminPlatformSettingsView().patch(
                    _req({"driver_min_payout": bad}))
                self.assertEqual(resp.status_code, 400, resp.data)
        cfg.refresh_from_db()
        self.assertEqual(cfg.driver_min_payout, before)
        # A clean 2dp value still saves.
        resp = AdminPlatformSettingsView().patch(
            _req({"driver_min_payout": "12.50"}))
        self.assertEqual(resp.status_code, 200, resp.data)
        cfg.refresh_from_db()
        self.assertEqual(str(cfg.driver_min_payout), "12.50")
