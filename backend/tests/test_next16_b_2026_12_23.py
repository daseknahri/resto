"""Kepoli next16 Track B: promo window must not silently widen.

Fresh: schedule_window treated time_start == time_end as an
overnight window that is open ALL day (now >= start in the evening,
now < end in the morning), so a zero-length promo/dish window
discounted / sold around the clock. HappyHour already skips
zero-length windows; equal times are closed here too.
Carried (promo strict): owner promo create/PATCH silently widened
the window -- days="mon" or ["monday"] became [] (every day),
an invalid/half time became "" (all day), equal times stored,
an invalid active_from/until became unbounded (create) or was
silently ignored (PATCH), and an invalid promo_type PATCH was
silently ignored. Invalid window fields are a hard 400 before any
create/mutation/save. Half-set legacy windows in schedule_window
stay open (pinned). Wallet OFF.
"""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


def _promo_namespace(**overrides):
    base = {
        "id": 3, "name": "Lunch", "description": "", "promo_type": "percentage",
        "discount_value": Decimal("10"), "min_order_amount": Decimal("0"),
        "days": ["mon"], "time_start": "09:00", "time_end": "17:00",
        "active_from": None, "active_until": None, "is_active": True,
        "max_uses": None, "use_count": 0, "is_platform_flash": False,
        "code": "", "created_at": datetime(2026, 1, 1, tzinfo=timezone.utc),
        "save": MagicMock(),
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class EqualTimeWindowTests(SimpleTestCase):
    def test_equal_times_closed_all_day(self):
        from menu.schedule_window import day_time_window_open

        for hour in (0, 8, 14, 23):
            with self.subTest(hour=hour):
                now = datetime(2026, 1, 5, hour, 0)  # Monday
                self.assertFalse(
                    day_time_window_open([], "14:00", "14:00", now_local=now))
                self.assertFalse(
                    day_time_window_open([], "00:00", "00:00", now_local=now))

    def test_normal_overnight_and_half_set_unchanged(self):
        from menu.schedule_window import day_time_window_open

        mon14 = datetime(2026, 1, 5, 14, 0)
        mon8 = datetime(2026, 1, 5, 8, 0)
        self.assertTrue(day_time_window_open([], "09:00", "17:00", now_local=mon14))
        self.assertFalse(day_time_window_open([], "09:00", "17:00", now_local=mon8))
        self.assertTrue(day_time_window_open([], "22:00", "02:00",
                                             now_local=datetime(2026, 1, 5, 23, 0)))
        # Pinned legacy: half-set window = all-day.
        self.assertTrue(day_time_window_open([], "09:00", "", now_local=mon8))
        # Pinned degrade: malformed (non-text) dish schedule times
        # read as blank, never hide the dish / crash.
        self.assertTrue(day_time_window_open("mon", 9, 11, now_local=mon14))
        self.assertTrue(day_time_window_open(["mon"], "", "", now_local=mon14))


class PromoCreateWindowStrictTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import OwnerPromotionListCreateView

        with patch("menu.views.Promotion") as promo_model:
            promo_model.objects.filter.return_value.exists.return_value = False
            promo_model.objects.create.return_value = _promo_namespace()
            request = SimpleNamespace(data=data)
            response = OwnerPromotionListCreateView().post(request)
        return response, promo_model

    def test_invalid_window_rejected_before_create(self):
        base = {"name": "Lunch", "discount_value": "10"}
        for override in (
                {"days": "mon"}, {"days": ["monday"]},
                {"days": ["mon", "bogus"]}, {"days": [1]},
                {"time_start": "9:00", "time_end": "17:00"},
                {"time_start": "14:00"},
                {"time_start": "14:00", "time_end": "14:00"},
                {"time_start": ["14:00"], "time_end": "17:00"},
                {"time_start": "25:00", "time_end": "26:00"},
                {"active_from": "not-a-date"},
                {"active_until": ["2026-02-01"]},
                {"active_from": "2026-02-01", "active_until": "2026-01-01"}):
            with self.subTest(override=override):
                response, promo_model = self._post({**base, **override})
                self.assertEqual(response.status_code, 400)
                promo_model.objects.create.assert_not_called()

    def test_valid_window_still_creates(self):
        response, promo_model = self._post({
            "name": "Lunch", "discount_value": "10", "days": ["mon", "tue"],
            "time_start": "09:00", "time_end": "17:00",
            "active_from": "2026-01-01", "active_until": "2026-02-01"})
        self.assertEqual(response.status_code, 201)
        kwargs = promo_model.objects.create.call_args.kwargs
        self.assertEqual(kwargs["days"], ["mon", "tue"])
        self.assertEqual(kwargs["time_start"], "09:00")
        self.assertEqual(str(kwargs["active_from"]), "2026-01-01")

    def test_no_window_still_creates(self):
        response, promo_model = self._post(
            {"name": "Always", "discount_value": "5"})
        self.assertEqual(response.status_code, 201)
        kwargs = promo_model.objects.create.call_args.kwargs
        self.assertEqual(kwargs["days"], [])
        self.assertEqual(kwargs["time_start"], "")


class PromoPatchWindowStrictTests(SimpleTestCase):
    def _patch(self, data):
        from menu.views import OwnerPromotionDetailView

        promo = _promo_namespace()
        view = OwnerPromotionDetailView()
        view._get_promo = lambda promo_id: (promo, None)
        with patch("menu.views.Promotion") as promo_model:
            promo_model.objects.filter.return_value.exclude.return_value \
                .exists.return_value = False
            response = view.patch(SimpleNamespace(data=data), 3)
        return response, promo

    def test_invalid_window_rejected_before_mutation(self):
        for data in (
                {"days": "mon"}, {"days": ["monday"]},
                {"time_start": "9:00"}, {"time_end": ""},
                {"time_start": "17:00"},  # equal to stored end
                {"time_start": ["09:00"]},
                {"active_from": "not-a-date"},
                {"active_from": "2026-03-01", "active_until": "2026-01-01"},
                {"promo_type": "bogus"}):
            with self.subTest(data=data):
                response, promo = self._patch(data)
                self.assertEqual(response.status_code, 400)
                promo.save.assert_not_called()
                self.assertEqual(promo.days, ["mon"])
                self.assertEqual(promo.time_start, "09:00")
                self.assertEqual(promo.time_end, "17:00")
                self.assertEqual(promo.promo_type, "percentage")

    def test_valid_window_patch_still_saves(self):
        response, promo = self._patch({
            "days": ["tue"], "time_start": "10:00", "time_end": "12:00"})
        self.assertEqual(response.status_code, 200)
        promo.save.assert_called_once()
        self.assertEqual(promo.days, ["tue"])
        self.assertEqual(promo.time_start, "10:00")
