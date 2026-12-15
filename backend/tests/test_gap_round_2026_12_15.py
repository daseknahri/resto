"""Gap round 15 Dec 2026 regression tests (all P2, safe validation).

- Public waitlist: field bounds (varchar/smallint overflow 500s),
  invalid email, past/absurd-horizon bookings.
- Analytics metadata: key/string caps, non-finite floats dropped
  (jsonb 500), huge ints stringified.
- Floor sections: table_ids/server_user_ids must be lists (a string
  iterated char-by-char onto real tables; int/dict 500'd after the
  name save), position clamped.
- Menu CSV import: huge price skips the row instead of rolling back
  the whole import with a 500; advertised 500-row cap enforced.
- Ride tip: NaN/Infinity/1e999 quantize raised outside the try (500).
- Delivery radius (owner + admin writers): NaN/Infinity/>100 refused
  (NaN silently disabled the out-of-range guard); admin delivery
  pricing decimals bounded to column max_digits.
"""
import math
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer, User
from accounts.ride_views import RideTipView
from accounts.views import OwnerDeliveryRadiusUpdateView
from menu.views import (
    AnalyticsEventInputSerializer,
    OwnerSectionDetailView,
    WaitlistJoinView,
    _import_menu_rows,
)


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.id = 5
    u.Roles = User.Roles
    return u


def _future(days=7):
    return (timezone.now() + timedelta(days=days)).isoformat()


class WaitlistBoundsTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = WaitlistJoinView.as_view()

    def _post(self, data):
        req = self.factory.post("/api/waitlist/", data, format="json")
        req.user = MagicMock(is_authenticated=False)
        return self.view(req)

    def _base(self, **kw):
        d = {"name": "Alice", "phone": "0612345678", "booked_for": _future()}
        d.update(kw)
        return d

    def test_past_booking_refused(self):
        resp = self._post(self._base(booked_for=_future(-1)))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_absurd_horizon_refused(self):
        resp = self._post(self._base(booked_for=_future(365)))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_email_refused(self):
        resp = self._post(self._base(email="not-an-email"))
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_oversized_fields_bounded_not_500(self):
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = MagicMock(id=3)
            resp = self._post(self._base(
                name="A" * 500, phone="0" * 200, notes="n" * 5000,
                party_size=999999,
            ))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = mock_we.objects.create.call_args.kwargs
        self.assertLessEqual(len(kwargs["name"]), 150)
        self.assertLessEqual(len(kwargs["phone"]), 50)
        self.assertLessEqual(len(kwargs["notes"]), 1000)
        self.assertLessEqual(kwargs["party_size"], 100)


class AnalyticsMetadataTests(SimpleTestCase):
    def test_metadata_caps_and_nonfinite(self):
        s = AnalyticsEventInputSerializer(data={
            "event_type": "page_view",
            "metadata": {
                **{f"k{i}": "x" * 500 for i in range(30)},
                "nan": float("nan"),
                "inf": float("inf"),
                "big": 10**40,
            },
        })
        # NaN/Infinity cannot round-trip DRF JSON in-process here; feed
        # the validator directly for those keys.
        safe = s.validate_metadata({
            **{f"k{i}": "x" * 500 for i in range(30)},
            "nan": math.nan, "inf": math.inf, "big": 10**40, "ok": "hi",
        })
        self.assertLessEqual(len(safe), 20)
        self.assertNotIn("nan", safe)
        self.assertNotIn("inf", safe)
        for v in safe.values():
            if isinstance(v, str):
                self.assertLessEqual(len(v), 120)


class SectionIdListTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerSectionDetailView.as_view()

    def _patch(self, data):
        req = self.factory.patch("/api/owner/sections/1/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        return self.view(req, section_id=1)

    @patch("menu.views.TableSection")
    def test_string_table_ids_refused_before_mutation(self, TS):
        section = MagicMock(id=1)
        TS.objects.filter.return_value.first.return_value = section
        resp = self._patch({"name": "New", "table_ids": "123"})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_ids")
        section.save.assert_not_called()

    @patch("menu.views.TableSection")
    def test_int_server_ids_refused(self, TS):
        TS.objects.filter.return_value.first.return_value = MagicMock(id=1)
        resp = self._patch({"server_user_ids": 9})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)


class MenuImportBoundsTests(SimpleTestCase):
    def _rows(self, rows):
        return iter(rows)

    @patch("menu.views.Dish")
    @patch("menu.views.Category")
    def test_huge_price_skips_row_not_whole_import(self, Cat, Dish):
        rows = [
            {"category_name": "Mains", "dish_name": "Gold", "price": "999999999999"},
            {"category_name": "Mains", "dish_name": "Soup", "price": "5.00"},
        ]
        Cat.objects.filter.return_value.first.return_value = MagicMock()
        Dish.objects.filter.return_value.exists.return_value = False
        Dish.objects.filter.return_value.count.return_value = 0
        with patch("menu.views._make_unique_slug", return_value="soup"):
            created_cats, created, skipped, errors = _import_menu_rows(
                self._rows(rows), MagicMock()
            )
        self.assertEqual(created, 1)
        self.assertEqual(skipped, 1)
        self.assertTrue(any("invalid price" in e for e in errors))

    @patch("menu.views.Dish")
    @patch("menu.views.Category")
    def test_row_cap_500(self, Cat, Dish):
        rows = [
            {"category_name": "Mains", "dish_name": f"D{i}", "price": "5"}
            for i in range(600)
        ]
        Cat.objects.filter.return_value.first.return_value = MagicMock()
        Dish.objects.filter.return_value.exists.return_value = False
        Dish.objects.filter.return_value.count.return_value = 0
        with patch("menu.views._make_unique_slug", return_value="d"):
            _cats, created, skipped, errors = _import_menu_rows(
                self._rows(rows), MagicMock()
            )
        self.assertEqual(created, 500)
        self.assertTrue(any("500 rows" in e for e in errors))


class RideTipNaNTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = RideTipView.as_view()

    @patch("accounts.ride_views.RideRequestThrottle.allow_request", return_value=True)
    def test_nonfinite_tip_400_not_500(self, _throttle):
        rider = MagicMock(spec=Customer)
        rider.id = 10
        rider.pk = 10
        for amount in ("NaN", "Infinity", "1e999", True):
            req = self.factory.post("/api/rides/1/tip/", {"amount": amount}, format="json")
            sess = MagicMock()
            sess.get = lambda k, d=None: {"customer_id": 10}.get(k, d)
            req.session = sess
            force_authenticate(req, user=rider)
            resp = self.view(req, ride_id=1)
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, amount)
            self.assertEqual(resp.data["code"], "bad_amount")


class DeliveryRadiusTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerDeliveryRadiusUpdateView.as_view()

    def _patch(self, data):
        req = self.factory.patch("/api/owner/delivery-radius/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1, schema_name="test")
        return self.view(req)

    def test_nan_infinity_huge_radius_400(self):
        for radius in ("NaN", "Infinity", 500):
            resp = self._patch({"delivery_radius_km": radius})
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, radius)
