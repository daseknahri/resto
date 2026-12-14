"""User decisions 14 Dec 2026: A3 signed-in COD-with-confirmation, driver
language option C (ask once, account-synced, Darija push), founding prices.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase


def _profile(**kw):
    base = dict(cod_enabled=False, cod_min_paid_orders=3, guest_cod_enabled=True,
                guest_cod_max_total=Decimal("300.00"))
    base.update(kw)
    return SimpleNamespace(**base)


def _customer(**kw):
    base = dict(id=7, wallet_balance=Decimal("0"), phone="+212612345678",
                locale="en", driver_locale="")
    base.update(kw)
    return SimpleNamespace(**base)


class SignedInConfirmationCodTests(SimpleTestCase):
    def _resolve(self, **kw):
        from menu.order_service import resolve_prepay_and_wallet

        args = dict(
            user=None, linked_customer=_customer(), profile=_profile(),
            fulfillment_type="delivery", total=Decimal("100"),
            is_scheduled=False, payment_method="cash",
            use_wallet_flag=False, guest_cod=False,
        )
        args.update(kw)
        return resolve_prepay_and_wallet(**args)

    def test_new_signed_in_customer_cash_passes_with_confirmation(self):
        with patch("menu.views._cod_eligible", return_value=False):
            requires, cod, use_wallet, deduction, err = self._resolve(
                confirmation_cod=True)
        self.assertTrue(requires)
        self.assertTrue(cod)
        self.assertFalse(use_wallet)
        self.assertIsNone(err)

    def test_without_confirmation_flag_wallet_dead_end_unchanged(self):
        with patch("menu.views._cod_eligible", return_value=False):
            *_, err = self._resolve(confirmation_cod=False)
        self.assertEqual(err[0]["code"], "wallet_insufficient")

    def test_scheduled_cash_never_confirmation_cod(self):
        with patch("menu.views._cod_eligible", return_value=False):
            *_, err = self._resolve(confirmation_cod=True, is_scheduled=True)
        self.assertEqual(err[0]["code"], "wallet_insufficient")

    def test_wallet_choice_not_forced_to_cash(self):
        with patch("menu.views._cod_eligible", return_value=False):
            *_, err = self._resolve(confirmation_cod=True, payment_method="wallet")
        self.assertEqual(err[0]["code"], "wallet_insufficient")


class DriverPushLocaleTests(SimpleTestCase):
    def test_account_choice_wins(self):
        from accounts.push import _JOB_OFFER_MESSAGES, _driver_push_locale

        cust = _customer(driver_locale="ary", locale="fr")
        self.assertEqual(_driver_push_locale(cust, _JOB_OFFER_MESSAGES), "ary")

    def test_never_chose_gets_french_not_english(self):
        from accounts.push import _JOB_OFFER_MESSAGES, _driver_push_locale

        self.assertEqual(
            _driver_push_locale(_customer(), _JOB_OFFER_MESSAGES), "fr")
        self.assertEqual(
            _driver_push_locale(None, _JOB_OFFER_MESSAGES), "fr")

    def test_explicit_english_choice_respected(self):
        from accounts.push import _JOB_OFFER_MESSAGES, _driver_push_locale

        cust = _customer(driver_locale="en")
        self.assertEqual(_driver_push_locale(cust, _JOB_OFFER_MESSAGES), "en")

    def test_darija_templates_exist_for_driver_pushes(self):
        from accounts.push import (
            _JOB_CANCELLED_MESSAGES,
            _JOB_OFFER_MESSAGES,
            _NEW_JOB_MESSAGES,
        )

        for messages in (_NEW_JOB_MESSAGES, _JOB_OFFER_MESSAGES,
                         _JOB_CANCELLED_MESSAGES):
            self.assertIn("ary", messages)
            self.assertTrue(messages["ary"]["title"])
            self.assertTrue(messages["ary"]["body"])


class FoundingPricesTests(SimpleTestCase):
    def test_seed_plans_defaults_carry_founding_prices(self):
        import inspect

        from tenancy.management.commands import seed_plans

        src = inspect.getsource(seed_plans)
        self.assertIn('"price_monthly": "99.00"', src)   # menu-only
        self.assertIn('"price_monthly": "249.00"', src)  # full Rostoy
