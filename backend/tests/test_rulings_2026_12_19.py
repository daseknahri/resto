"""19 Dec 2026 evening rulings: wallet licence gate, driver papers,
waiter confirms every table round.

Production defaults: WALLET_REAL_MONEY_ENABLED=False,
DRIVER_PAPERS_REQUIRED=True. conftest opts the legacy suite in;
these tests override back to production values.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase, override_settings


class ProductionDefaultsTests(SimpleTestCase):
    def test_settings_defaults_in_source(self):
        import pathlib
        from django.conf import settings
        src = pathlib.Path(settings.BASE_DIR, "config", "settings.py").read_text(encoding="utf-8")
        self.assertIn('WALLET_REAL_MONEY_ENABLED = parse_bool_env("WALLET_REAL_MONEY_ENABLED", False)', src)
        self.assertIn('DRIVER_PAPERS_REQUIRED = parse_bool_env("DRIVER_PAPERS_REQUIRED", True)', src)
        self.assertIn('SHARED_WALLET_ENABLED = parse_bool_env("SHARED_WALLET_ENABLED", False)', src)


@override_settings(WALLET_REAL_MONEY_ENABLED=False)
class WalletLicenceGateDbTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer
        self.customer = Customer.objects.create(
            name="Client", phone="+212600000099", phone_verified=True,
            wallet_balance=Decimal("100.00"))

    def test_money_in_and_spend_blocked_exits_allowed(self):
        # conftest opts legacy suite in; re-assert production gate here.
        with self.settings(WALLET_REAL_MONEY_ENABLED=False):
            self._gate_off()

    def _gate_off(self):
        from accounts.models import WalletTransaction
        from accounts.wallet_service import (
            WalletRealMoneyDisabled, credit_wallet, debit_wallet)
        for tx_type in (WalletTransaction.Type.TOPUP, WalletTransaction.Type.BONUS,
                        WalletTransaction.Type.TRANSFER_IN):
            with self.assertRaises(WalletRealMoneyDisabled):
                credit_wallet(self.customer.id, "10.00", tx_type=tx_type,
                              idempotency_key=f"gate-{tx_type}")
        with self.assertRaises(WalletRealMoneyDisabled):
            debit_wallet(self.customer.id, "10.00",
                         tx_type=WalletTransaction.Type.PAYMENT,
                         idempotency_key="gate-pay")
        # Refund in + cash-out out still move (money exit / correction).
        credit_wallet(self.customer.id, "10.00",
                      tx_type=WalletTransaction.Type.REFUND,
                      idempotency_key="gate-refund")
        debit_wallet(self.customer.id, "10.00",
                     tx_type=WalletTransaction.Type.CASHOUT,
                     idempotency_key="gate-cashout")
        # Already-paid PSP money still credits (never strand paid money).
        credit_wallet(self.customer.id, "25.00", already_paid=True,
                      idempotency_key="gate-paid")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("125.00"))

    @override_settings(WALLET_REAL_MONEY_ENABLED=True)
    def test_enabled_allows_topup_and_spend(self):
        from accounts.wallet_service import credit_wallet, debit_wallet
        credit_wallet(self.customer.id, "50.00", idempotency_key="on-topup")
        debit_wallet(self.customer.id, "50.00", idempotency_key="on-pay")
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.wallet_balance, Decimal("100.00"))


class DriverPapersGateTests(SimpleTestCase):
    def _driver(self, **kw):
        base = dict(driver_id_doc_url="x", driver_licence_url="x",
                    driver_insurance_url="x", driver_registration_url="x")
        base.update(kw)
        return SimpleNamespace(**base)

    @override_settings(DRIVER_PAPERS_REQUIRED=True)
    def test_missing_papers_listed(self):
        from accounts.views import _driver_papers_missing
        self.assertEqual(_driver_papers_missing(self._driver()), [])
        self.assertEqual(
            _driver_papers_missing(self._driver(driver_insurance_url="",
                                                driver_registration_url="")),
            ["insurance", "registration"])

    @override_settings(DRIVER_PAPERS_REQUIRED=False)
    def test_gate_disabled_returns_empty(self):
        from accounts.views import _driver_papers_missing
        self.assertEqual(
            _driver_papers_missing(self._driver(driver_id_doc_url="")), [])


class TableConfirmEveryRoundTests(SimpleTestCase):
    def test_no_auto_confirm_policy(self):
        from menu import table_session_service as svc
        self.assertTrue(svc.CONFIRM_EVERY_GUEST_ROUND)
        self.assertFalse(hasattr(svc, "CONFIRM_EVERY_UNSIGNED_ROUND"))
