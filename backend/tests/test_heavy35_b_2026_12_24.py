"""Kepoli heavy35 Track B: remaining inline int()-on-digit-string lanes.

next53-b fixed _strict_bulk_ids and named the residuals swept here:
price-preview/reorder pool option_ids and section table/server id
lists, plus the same shape in the shared checkout option binder
(price_line_options, both order lanes), the marketplace option-id
collect, and loyalty/redeem digit parsing. Pre-fix, a >4300-digit id
crashed int() (500), a superscript digit passed isdigit() then
crashed int(), an Arabic-Indic digit string parsed onto a real
option/table/server/points value never typed in ASCII, and garbage
section ids were silently dropped -- clearing membership (full-set
replace) instead of refusing. Wallet OFF in prod; no wallet lane
touched.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User as _AuthUser
from menu.order_service import price_line_options, strict_redeem_points
from menu.views import OwnerSectionDetailView, ReorderResolveView

HUGE_DIGITS = "9" * 5000
ARABIC_1 = "\u0661"  # Arabic-Indic digit one: isdigit() and int() == 1
SUPERSCRIPT_2 = "\u00b2"  # isdigit() True, int() raises ValueError


def _dish():
    return SimpleNamespace(slug="burger", name="Burger")


def _options():
    return {
        1: SimpleNamespace(
            id=1, name="Cheese", price_delta=Decimal("2.00"),
            dish=SimpleNamespace(slug="burger")),
    }


class PriceLineOptionIdTests(SimpleTestCase):
    def _price(self, option_ids):
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            return price_line_options(
                _dish(), option_ids, _options(), Decimal("10.00"))

    def test_clean_ids_still_price(self):
        for ids in ([1], ["1"], ["01"]):
            unit, snaps, err = self._price(ids)
            self.assertIsNone(err, ids)
            self.assertEqual(unit, Decimal("12.00"))
            self.assertEqual([s["id"] for s in snaps], [1])

    def test_huge_and_superscript_ids_refuse_not_crash(self):
        for ids in ([HUGE_DIGITS], [SUPERSCRIPT_2], [10 ** 30]):
            _unit, _snaps, err = self._price(ids)
            self.assertIsNotNone(err, ids[:1])
            self.assertEqual(err["code"], "stale_options")

    def test_unicode_digit_does_not_alias_real_option(self):
        _unit, _snaps, err = self._price([ARABIC_1])
        self.assertIsNotNone(err)
        self.assertEqual(err["code"], "stale_options")

    def test_non_list_option_ids_refuse_not_iterate(self):
        for ids in ("1", 1, {"1": True}):
            _unit, _snaps, err = self._price(ids)
            self.assertIsNotNone(err, ids)
            self.assertEqual(err["code"], "stale_options")


class DummyReorderView(ReorderResolveView):
    test_profile = None
    test_dishes = {}
    test_options = {}

    def _profile_for_tenant(self, tenant):
        return self.__class__.test_profile

    def _fetch_dishes(self, slugs, can_preview):
        return {s: self.__class__.test_dishes[s]
                for s in slugs if s in self.__class__.test_dishes}

    def _fetch_options(self, option_ids, can_preview):
        return {oid: self.__class__.test_options[oid]
                for oid in option_ids if oid in self.__class__.test_options}

    def _can_preview_unpublished(self, tenant):
        return False


class ReorderPoolTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        DummyReorderView.test_profile = SimpleNamespace()
        DummyReorderView.test_dishes = {
            "burger": SimpleNamespace(
                slug="burger", name="Burger", price=Decimal("10.00"),
                currency="USD", category_id=1),
        }
        DummyReorderView.test_options = _options()
        hh = mock.patch("menu.views.get_active_happy_hours", return_value=[])
        hh.start()
        self.addCleanup(hh.stop)

    def _request(self, payload):
        req = self.factory.post("/api/reorder-resolve/", payload, format="json")
        req.tenant = SimpleNamespace(id=1, name="Demo")
        return DummyReorderView.as_view()(req)

    def test_pool_clean_ids_price(self):
        resp = self._request({"slugs": ["burger"], "option_ids": [1]})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            Decimal(resp.data["items"][0]["current_price"]), Decimal("12.00"))

    def test_pool_huge_superscript_unicode_do_not_crash_or_alias(self):
        # Heavy36 union pin flip: next54-B refuse-garbage wins over
        # heavy35-B drop-stale -- a silently dropped pool entry
        # reprices the reorder without its options. Refuse, never
        # crash or alias onto a real option.
        for pool in ([HUGE_DIGITS], [SUPERSCRIPT_2], [ARABIC_1], [10 ** 30]):
            resp = self._request({"slugs": ["burger"], "option_ids": pool})
            self.assertEqual(
                resp.status_code, status.HTTP_400_BAD_REQUEST, pool)
            self.assertEqual(resp.data["code"], "invalid_items")

    def test_pool_non_list_refused_not_char_iterated(self):
        for pool in ("1", 1, {"1": True}):
            resp = self._request({"slugs": ["burger"], "option_ids": pool})
            self.assertEqual(
                resp.status_code, status.HTTP_400_BAD_REQUEST, pool)
            self.assertEqual(resp.data["code"], "invalid_items")


def _owner():
    u = MagicMock()
    u.id = 9
    u.pk = 9
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = _AuthUser.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.Roles = _AuthUser.Roles
    return u


class SectionIdListTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerSectionDetailView.as_view()

    def _patch(self, data):
        req = self.factory.patch(
            "/api/owner/sections/1/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        return req

    def _run(self, data):
        section = MagicMock(id=1, color="", position=0, is_active=True)
        section.name = "Terrace"
        section.tables.all.return_value = []
        section.servers.all.return_value = []
        with patch("menu.views.TableSection") as TS, \
                patch("menu.views.TableLink") as TL, \
                patch("menu.views.SectionServer") as SS:
            TS.objects.filter.return_value.first.return_value = section
            resp = self.view(self._patch(data), section_id=1)
            return resp, section, TL, SS

    def test_garbage_table_ids_refuse_and_keep_membership(self):
        for ids in (["x"], [ARABIC_1], [SUPERSCRIPT_2], [HUGE_DIGITS],
                    [True], [1.5], [-3], [0], [None], [2147483648]):
            resp, section, TL, _SS = self._run(
                {"name": "New", "table_ids": ids})
            self.assertEqual(
                resp.status_code, status.HTTP_400_BAD_REQUEST, ids)
            self.assertEqual(resp.data["code"], "invalid_ids")
            # No partial mutation: name save and membership replace
            # must not have landed before the refusal.
            section.save.assert_not_called()
            TL.objects.filter.assert_not_called()

    def test_garbage_server_ids_refuse_and_keep_membership(self):
        for ids in (["x"], [ARABIC_1], [HUGE_DIGITS], [False]):
            resp, section, _TL, SS = self._run({"server_user_ids": ids})
            self.assertEqual(
                resp.status_code, status.HTTP_400_BAD_REQUEST, ids)
            self.assertEqual(resp.data["code"], "invalid_ids")
            section.save.assert_not_called()
            SS.objects.filter.assert_not_called()

    def test_clean_and_empty_id_lists_still_replace(self):
        resp, _section, TL, _SS = self._run({"table_ids": [3, "4"]})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        TL.objects.filter.assert_called()
        resp, _section, TL, _SS = self._run({"table_ids": []})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class LoyaltyDigitTests(SimpleTestCase):
    def test_redeem_points_unicode_refused(self):
        self.assertEqual(strict_redeem_points("120"), 120)
        self.assertEqual(strict_redeem_points(120), 120)
        self.assertIsNone(strict_redeem_points("\u0661\u0662\u0660"))
        self.assertIsNone(strict_redeem_points(SUPERSCRIPT_2))

    def test_loyalty_grant_unicode_delta_refused_before_db(self):
        from menu.views import OwnerCustomerLoyaltyGrantView

        factory = APIRequestFactory()
        req = factory.post(
            "/api/owner/customers/5/loyalty-grant/",
            {"delta": "\u0665", "reason": "x"}, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        resp = OwnerCustomerLoyaltyGrantView.as_view()(req, customer_id=5)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "invalid_delta")


class MarketplaceFingerprintOptionTests(SimpleTestCase):
    def test_unicode_option_id_garbage_distinct_not_clean_alias(self):
        from menu.order_service import _idem_mkt_option_ids

        self.assertEqual(_idem_mkt_option_ids([1]), [1])
        self.assertEqual(_idem_mkt_option_ids(["1"]), [1])
        self.assertNotEqual(_idem_mkt_option_ids([ARABIC_1]), [1])
        self.assertNotEqual(_idem_mkt_option_ids([SUPERSCRIPT_2]), [2])
