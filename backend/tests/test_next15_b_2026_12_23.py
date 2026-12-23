"""Kepoli next15 Track B: loyalty config strictness + use_wallet.

Fresh: OwnerLoyaltyView.patch bool()-coerced enabled/tier_enabled
("false" ENABLED the loyalty programme / tiers), int()-truncated
points/thresholds (1.9/True), silently ignored invalid values
(pass) while saving the rest, and accepted bool/list money. The
whole PATCH is now validated strict before any mutation/save;
invalid is a hard 400 and nothing changes.
Carried (use_wallet): checkout bool()-coerced use_wallet, so
"use_wallet": "false" debited the wallet (menu resolve_prepay_
and_wallet + marketplace lane) and fingerprinted as wallet-on.
Non-boolean use_wallet is a 400 before any deduction; the
idempotency fingerprint only counts a real True. Wallet OFF
(licence gate unchanged).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _cfg():
    return SimpleNamespace(
        enabled=False, points_per_unit=10, redeem_threshold=100,
        points_value=Decimal("0.0100"), tier_enabled=False,
        tier_silver_threshold=500, tier_gold_threshold=2000,
        tier_silver_multiplier=Decimal("1.50"),
        tier_gold_multiplier=Decimal("2.00"),
        first_order_bonus_points=0, birthday_bonus_points=0,
        save=MagicMock())


class LoyaltyConfigStrictTests(SimpleTestCase):
    def _patch(self, data):
        from menu.views import OwnerLoyaltyView

        cfg = _cfg()
        view = OwnerLoyaltyView()
        view._get_or_create_config = lambda: cfg
        view._serialize = lambda c, include_stats=False: {"enabled": c.enabled}
        response = view.patch(SimpleNamespace(data=data))
        return response, cfg

    def test_coercions_rejected_and_nothing_saved(self):
        bad = (
            {"enabled": "false"}, {"enabled": 1}, {"tier_enabled": "false"},
            {"points_per_unit": 1.9}, {"points_per_unit": True},
            {"points_per_unit": "abc"}, {"points_per_unit": 0},
            {"points_per_unit": -5}, {"redeem_threshold": 1.9},
            {"redeem_threshold": 0}, {"points_value": True},
            {"points_value": ["0.02"]}, {"points_value": "nan"},
            {"points_value": "inf"}, {"points_value": "0"},
            {"points_value": "-1"}, {"tier_silver_threshold": 1.9},
            {"tier_gold_threshold": True},
            {"first_order_bonus_points": -1},
            {"birthday_bonus_points": 2.5},
            {"tier_silver_multiplier": True},
            {"tier_silver_multiplier": "0.50"},
            {"tier_gold_multiplier": ["2"]},
            # Valid leg + invalid leg: whole PATCH refused, no partial.
            {"enabled": True, "points_per_unit": "abc"},
        )
        for data in bad:
            with self.subTest(data=data):
                response, cfg = self._patch(data)
                self.assertEqual(response.status_code, 400)
                cfg.save.assert_not_called()
                self.assertFalse(cfg.enabled)
                self.assertEqual(cfg.points_per_unit, 10)

    def test_valid_patch_still_saves(self):
        response, cfg = self._patch({
            "enabled": True, "points_per_unit": "5",
            "redeem_threshold": 50, "points_value": "0.0200",
            "tier_enabled": False, "tier_silver_threshold": 300,
            "first_order_bonus_points": 20,
            "tier_gold_multiplier": "2.50"})
        self.assertEqual(response.status_code, 200)
        cfg.save.assert_called_once()
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.points_per_unit, 5)
        self.assertEqual(cfg.points_value, Decimal("0.0200"))


class UseWalletStrictTests(SimpleTestCase):
    def _resolve(self, flag):
        from menu.order_service import resolve_prepay_and_wallet

        linked = SimpleNamespace(id=1, wallet_balance=Decimal("100"))
        with patch("accounts.wallet_service.wallet_real_money_enabled",
                   return_value=True):
            return resolve_prepay_and_wallet(
                user=None, linked_customer=linked, profile=None,
                fulfillment_type="dine_in", total=Decimal("10"),
                is_scheduled=False, payment_method="cash",
                use_wallet_flag=flag)

    def test_non_bool_use_wallet_rejected_no_deduction(self):
        for flag in ("false", "true", 1, 0, ["yes"]):
            with self.subTest(flag=flag):
                _pre, _cod, use_wallet, deduction, error = self._resolve(flag)
                self.assertFalse(use_wallet)
                self.assertEqual(deduction, Decimal("0"))
                self.assertIsNotNone(error)
                self.assertEqual(error[1], 400)

    def test_bool_use_wallet_unchanged(self):
        _pre, _cod, use_wallet, deduction, error = self._resolve(False)
        self.assertFalse(use_wallet)
        self.assertEqual(deduction, Decimal("0"))
        self.assertIsNone(error)
        _pre, _cod, use_wallet, deduction, error = self._resolve(True)
        self.assertTrue(use_wallet)
        self.assertEqual(deduction, Decimal("10"))
        self.assertIsNone(error)
        _pre, _cod, use_wallet, deduction, error = self._resolve(None)
        self.assertFalse(use_wallet)
        self.assertIsNone(error)

    def test_fingerprint_only_real_true_counts(self):
        from menu.order_service import checkout_idempotency_fingerprint

        base = {"items": [], "fulfillment_type": "pickup"}
        off = checkout_idempotency_fingerprint({**base, "use_wallet": False})
        for flag in ("false", "true", 1, ["yes"], None):
            with self.subTest(flag=flag):
                self.assertEqual(
                    checkout_idempotency_fingerprint(
                        {**base, "use_wallet": flag}), off)
        self.assertNotEqual(
            checkout_idempotency_fingerprint({**base, "use_wallet": True}),
            off)
