"""Kepoli next17 Track B: non-finite promo discount + malformed date bound.

Fresh: a stored NaN discount_value crashed checkout -- max()/min()
comparisons with Decimal NaN raise InvalidOperation in both the
direct (_compute_promo_discount) and marketplace copies, the badge
int(float(NaN)) crashed the listing, and a NaN min_order_amount
crashed the marketplace gate. Infinity percentage clamped to 100%
(free food) and Infinity fixed took the whole subtotal. A
non-finite/bool/unparseable discount is no discount, everywhere.
Carried (promo window strict, read side): next16 made owner
create/PATCH refuse a malformed window, but a legacy/denorm promo
whose active_from/active_until was unparseable still read as
UNBOUNDED (coerce_date -> None), so an expired-by-intent promo
discounted forever; a datetime bound crashed the date comparison.
A present-but-unparseable bound makes the promo inactive; a
datetime bound reads as its date. Wallet OFF.
"""
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils import timezone


def _promo(**kw):
    base = dict(promo_type="percentage", discount_value=Decimal("10"),
                days=[], time_start="", time_end="",
                active_from=None, active_until=None)
    base.update(kw)
    return SimpleNamespace(**base)


class NonFinitePromoDiscountTests(SimpleTestCase):
    def test_compute_discount_non_finite_is_zero(self):
        from menu.views import _compute_promo_discount

        for ptype in ("percentage", "fixed"):
            for bad in (Decimal("NaN"), Decimal("Infinity"),
                        Decimal("-Infinity"), "NaN", "inf", True,
                        None, [10], "abc"):
                with self.subTest(promo_type=ptype, value=bad):
                    promo = _promo(promo_type=ptype, discount_value=bad)
                    self.assertEqual(
                        _compute_promo_discount(
                            promo, Decimal("200"), Decimal("20")),
                        Decimal("0.00"))

    def test_compute_discount_valid_still_discounts(self):
        from menu.views import _compute_promo_discount

        self.assertEqual(
            _compute_promo_discount(_promo(), Decimal("200"),
                                    Decimal("20")),
            Decimal("20.00"))
        self.assertEqual(
            _compute_promo_discount(
                _promo(promo_type="fixed", discount_value=Decimal("30")),
                Decimal("200"), Decimal("20")),
            Decimal("30.00"))
        self.assertEqual(
            _compute_promo_discount(
                _promo(promo_type="free_delivery"),
                Decimal("200"), Decimal("20")),
            Decimal("20"))

    def test_shared_helper_non_finite_is_zero(self):
        from menu.promos import promo_discount_amount

        for bad in (Decimal("NaN"), Decimal("Infinity"), True, "x"):
            with self.subTest(value=bad):
                self.assertEqual(
                    promo_discount_amount(
                        "percentage", bad, Decimal("200"),
                        Decimal("20")),
                    Decimal("0.00"))
        self.assertEqual(
            promo_discount_amount("percentage", Decimal("10"),
                                  Decimal("200"), Decimal("20")),
            Decimal("20.00"))

    def test_badge_non_finite_skipped_not_crash(self):
        from accounts.views import _promo_badge_from_denorm

        now = timezone.now()
        for bad in ("NaN", "Infinity", None, "abc", True):
            with self.subTest(value=bad):
                promos = [{"promo_type": "percentage",
                           "discount_value": bad, "days": [],
                           "time_start": "", "time_end": "",
                           "active_from": None, "active_until": None}]
                self.assertIsNone(
                    _promo_badge_from_denorm(promos, now_local=now))
        promos = [{"promo_type": "percentage", "discount_value": "10",
                   "days": [], "time_start": "", "time_end": "",
                   "active_from": None, "active_until": None}]
        self.assertEqual(
            _promo_badge_from_denorm(promos, now_local=now), "10% off")


class MalformedPromoDateBoundTests(SimpleTestCase):
    def test_unparseable_bound_is_inactive(self):
        from menu.promos import promo_is_active

        now = timezone.now()
        for field in ("active_from", "active_until"):
            for bad in ("not-a-date", "2026-13-40", True, 20261223,
                        ["2026-01-01"]):
                with self.subTest(field=field, value=bad):
                    self.assertFalse(promo_is_active(
                        _promo(**{field: bad}), now_local=now))
                    as_dict = {"days": [], "time_start": "",
                               "time_end": "", "active_from": None,
                               "active_until": None, field: bad}
                    self.assertFalse(promo_is_active(
                        as_dict, now_local=now))

    def test_datetime_bound_reads_as_its_date(self):
        from menu.promos import promo_is_active

        now = timezone.now()
        yesterday = datetime.now(dt_timezone.utc) - timedelta(days=1)
        tomorrow = datetime.now(dt_timezone.utc) + timedelta(days=1)
        self.assertFalse(promo_is_active(
            _promo(active_until=yesterday), now_local=now))
        self.assertTrue(promo_is_active(
            _promo(active_from=yesterday, active_until=tomorrow),
            now_local=now))

    def test_blank_and_valid_bounds_unchanged(self):
        from menu.promos import promo_is_active

        now = timezone.now()
        today = now.date()
        self.assertTrue(promo_is_active(_promo(), now_local=now))
        self.assertTrue(promo_is_active(
            _promo(active_from="", active_until=""), now_local=now))
        self.assertTrue(promo_is_active(
            _promo(active_from=today.isoformat(),
                   active_until=today.isoformat()), now_local=now))
        self.assertFalse(promo_is_active(
            _promo(active_until=(today - timedelta(days=1)).isoformat()),
            now_local=now))
