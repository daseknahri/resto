"""
Tests for _reverse_loyalty_for_cancelled_order — on cancellation, claw back points
EARNED at placement and restore points SPENT as a checkout discount.

Unit-level (SimpleTestCase + mocks — no real DB). The customer-row lock + atomic block
are patched out; this verifies the net delta + zero-clamp arithmetic and the no-op paths.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from menu.views import _reverse_loyalty_for_cancelled_order


def _noop_atomic():
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=None)
    cm.__exit__ = MagicMock(return_value=False)
    return cm


def _order(customer_id=7, earned=0, redeemed=0, first_bonus=0, bday_bonus=0, ref_bonus=0):
    return SimpleNamespace(
        customer_id=customer_id,
        points_earned=earned,
        redeemed_loyalty_points=redeemed,
        first_order_bonus_points_granted=first_bonus,
        birthday_bonus_points_granted=bday_bonus,
        referral_reward_points_granted=ref_bonus,
        order_number="ORD-1",
    )


class ReverseLoyaltyTests(SimpleTestCase):
    def setUp(self):
        self._patchers = {
            "cust": patch("accounts.models.Customer"),
            "atomic": patch("django.db.transaction.atomic", return_value=_noop_atomic()),
        }
        self.m = {k: p.start() for k, p in self._patchers.items()}
        self.cust = MagicMock()
        self.cust.loyalty_points = 0
        self.cust.save = MagicMock()
        self.m["cust"].objects.select_for_update.return_value.get.return_value = self.cust

    def tearDown(self):
        for p in self._patchers.values():
            p.stop()

    def _run(self, order):
        _reverse_loyalty_for_cancelled_order(order)

    def test_no_customer_is_noop(self):
        self._run(_order(customer_id=None, earned=100))
        self.m["cust"].objects.select_for_update.assert_not_called()

    def test_zero_delta_is_noop(self):
        # earned == restored → no net change → no lock/save
        self._run(_order(earned=50, redeemed=50))
        self.m["cust"].objects.select_for_update.assert_not_called()

    def test_clawback_earned_points(self):
        self.cust.loyalty_points = 300
        self._run(_order(earned=100, redeemed=0))
        self.assertEqual(self.cust.loyalty_points, 200)
        self.cust.save.assert_called_once()

    def test_restore_redeemed_points(self):
        self.cust.loyalty_points = 40
        self._run(_order(earned=0, redeemed=50))
        self.assertEqual(self.cust.loyalty_points, 90)

    def test_net_of_earned_and_redeemed(self):
        self.cust.loyalty_points = 500
        self._run(_order(earned=100, redeemed=30))  # delta = -70
        self.assertEqual(self.cust.loyalty_points, 430)

    def test_clamped_at_zero(self):
        self.cust.loyalty_points = 20
        self._run(_order(earned=100, redeemed=0))  # would be -80 → clamp 0
        self.assertEqual(self.cust.loyalty_points, 0)

    def test_cancel_destination_after_full_transfer_restores_redeemed(self):
        # R9-05: dest carries the moved earned 10 + redeemed 40. Cancelling it
        # claws back 10 and restores 40 (net +30): 70 -> 100.
        self.cust.loyalty_points = 70
        self._run(_order(earned=10, redeemed=40))
        self.assertEqual(self.cust.loyalty_points, 100)

    def test_cancel_source_after_partial_transfer_claws_only_remaining(self):
        # R9-18: src 100 (earned 10) -> 50 moved to dest, src keeps 5. Cancelling
        # the source claws back only the remaining 5, not the moved share.
        self.cust.loyalty_points = 100
        self._run(_order(earned=5, redeemed=0))
        self.assertEqual(self.cust.loyalty_points, 95)

    def test_cancel_destination_after_partial_transfer_claws_moved_share(self):
        # R9-18: dest carried its own 2 + the moved 5 = 7. Cancelling the dest
        # claws back all 7, including the moved share.
        self.cust.loyalty_points = 100
        self._run(_order(earned=7, redeemed=0))
        self.assertEqual(self.cust.loyalty_points, 93)

class ReverseMilestoneBonusTests(SimpleTestCase):
    """R7-04: milestone bonuses recorded on the order are clawed back on cancel —
    otherwise place → cancel → place mints points with zero spend."""

    def setUp(self):
        self._patchers = {
            "cust": patch("accounts.models.Customer"),
            "atomic": patch("django.db.transaction.atomic", return_value=_noop_atomic()),
        }
        self.m = {k: p.start() for k, p in self._patchers.items()}
        self.cust = MagicMock()
        self.cust.loyalty_points = 0
        self.cust.save = MagicMock()
        self.m["cust"].objects.select_for_update.return_value.get.return_value = self.cust

    def tearDown(self):
        for p in self._patchers.values():
            p.stop()

    def test_clawback_first_order_bonus(self):
        self.cust.loyalty_points = 300
        _reverse_loyalty_for_cancelled_order(_order(first_bonus=100))
        self.assertEqual(self.cust.loyalty_points, 200)
        self.cust.save.assert_called_once()

    def test_clawback_birthday_bonus(self):
        self.cust.loyalty_points = 300
        _reverse_loyalty_for_cancelled_order(_order(bday_bonus=50))
        self.assertEqual(self.cust.loyalty_points, 250)

    def test_bonus_reversal_clamped_at_zero(self):
        self.cust.loyalty_points = 20
        _reverse_loyalty_for_cancelled_order(_order(first_bonus=100))
        self.assertEqual(self.cust.loyalty_points, 0)

    def test_bonus_plus_earned_net(self):
        self.cust.loyalty_points = 500
        _reverse_loyalty_for_cancelled_order(_order(earned=100, first_bonus=100, redeemed=30))
        # delta = 30 - 100 - 100 = -170
        self.assertEqual(self.cust.loyalty_points, 330)


class ReverseReferralRewardTests(SimpleTestCase):
    """R7-27: the referral grant is recorded on the order, so cancel reverses it
    for BOTH the referee and the referrer."""

    def setUp(self):
        self._patchers = {
            "cust": patch("accounts.models.Customer"),
            "atomic": patch("django.db.transaction.atomic", return_value=_noop_atomic()),
        }
        self.m = {k: p.start() for k, p in self._patchers.items()}

    def tearDown(self):
        for p in self._patchers.values():
            p.stop()

    def _run(self, order, referee_points, referrer_points):
        referee = MagicMock()
        referee.loyalty_points = referee_points
        referee.referred_by_id = 2
        referee.save = MagicMock()
        referrer = MagicMock()
        referrer.loyalty_points = referrer_points
        referrer.save = MagicMock()
        self.m["cust"].objects.select_for_update.return_value.get.side_effect = [
            referee, referrer
        ]
        _reverse_loyalty_for_cancelled_order(order)
        return referee, referrer

    def test_clawback_referral_from_both_sides(self):
        """Pack sketch: cancel a paid first order → both balances reversed by 100."""
        referee, referrer = self._run(_order(ref_bonus=100), 300, 500)
        self.assertEqual(referee.loyalty_points, 200)
        self.assertEqual(referrer.loyalty_points, 400)
        referee.save.assert_called_once()
        referrer.save.assert_called_once()

    def test_referral_reversal_clamped_at_zero(self):
        referee, referrer = self._run(_order(ref_bonus=100), 20, 30)
        self.assertEqual(referee.loyalty_points, 0)
        self.assertEqual(referrer.loyalty_points, 0)

    def test_deleted_referrer_does_not_block_referee(self):
        from accounts.models import Customer as _Customer
        referee = MagicMock()
        referee.loyalty_points = 300
        referee.referred_by_id = 2
        referee.save = MagicMock()
        self.m["cust"].objects.select_for_update.return_value.get.side_effect = [
            referee, _Customer.DoesNotExist("gone")
        ]
        _reverse_loyalty_for_cancelled_order(_order(ref_bonus=100))
        self.assertEqual(referee.loyalty_points, 200)
        referee.save.assert_called_once()
