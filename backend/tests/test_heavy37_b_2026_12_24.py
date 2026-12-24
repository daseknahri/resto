"""Kepoli heavy37 Track B: money lanes heavy36-B did not sweep.

heavy36-B refused unicode/underscore digit spellings in tip/qty/fee/
drawer/promo/loyalty/admin lanes, but sibling money parsers still
parsed them (Decimal()/int() accept Arabic-Indic/fullwidth digits and
"1_0"): flash-sale discount + redemption cap, menu photo-import price
(model read invented a price), wallet service _money boundary,
table-session _finite_money, bulk dish reprice value. Flash discount
also absorbed sub-cent percents (12.345 -> DB rounds to 12.35/12.34)
and max_redemptions had no int4 bound (huge -> DB 500). Wallet OFF
incl. legacy; service boundary guarded as same shape, no lane enabled.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

AR = {"0": "\u0660", "1": "\u0661", "2": "\u0662", "4": "\u0664",
      "5": "\u0665"}
AR5 = AR["5"]
AR10 = AR["1"] + AR["0"]
AR15 = AR["1"] + AR["5"]
AR45 = AR["4"] + AR["5"]
FULLWIDTH_5 = "\uff15"


class FlashSaleSpellingTests(SimpleTestCase):
    def test_discount_refuses_unicode_underscore_subcent(self):
        from accounts.views import _parse_flash_sale_discount

        for bad in (AR15, FULLWIDTH_5, "1_0", "12.345", "0.001",
                    True, [15], {"v": 15}):
            self.assertIsNone(_parse_flash_sale_discount(bad), bad)
        self.assertEqual(_parse_flash_sale_discount("15"), Decimal("15"))
        self.assertEqual(
            _parse_flash_sale_discount("12.50"), Decimal("12.50"))
        self.assertEqual(_parse_flash_sale_discount(15), Decimal("15"))

    def test_max_redemptions_refuses_unicode_underscore_huge(self):
        from accounts.views import (
            _FLASH_SALE_MAX_REDEMPTIONS_INVALID as INVALID,
            _parse_flash_sale_max_redemptions,
        )

        for bad in (AR10, "1_0", 2147483648, "9999999999", "9" * 30):
            self.assertIs(
                _parse_flash_sale_max_redemptions(bad), INVALID, bad)
        self.assertEqual(_parse_flash_sale_max_redemptions("100"), 100)
        self.assertEqual(_parse_flash_sale_max_redemptions(100), 100)
        self.assertIsNone(_parse_flash_sale_max_redemptions(None))


class PhotoImportPriceTests(SimpleTestCase):
    def test_clean_price_refuses_unicode_underscore(self):
        from menu.photo_import import _clean_price

        for bad in (AR45, "4_5", FULLWIDTH_5):
            self.assertIsNone(_clean_price(bad), bad)
        self.assertEqual(_clean_price("45"), "45.00")
        self.assertEqual(_clean_price("45,50"), "45.50")
        self.assertEqual(_clean_price("45 DH"), "45.00")
        self.assertEqual(_clean_price(45), "45.00")


class WalletMoneyBoundaryTests(SimpleTestCase):
    def test_money_refuses_unicode_underscore_strings(self):
        from accounts.wallet_service import WalletError, _money

        for bad in (AR10, "1_0", FULLWIDTH_5):
            with self.assertRaises(WalletError, msg=bad):
                _money(bad)
        self.assertEqual(_money("10.00"), Decimal("10.00"))
        self.assertEqual(_money(Decimal("10.00")), Decimal("10.00"))
        self.assertEqual(_money(10), Decimal("10.00"))


class TableSessionMoneyTests(SimpleTestCase):
    def test_finite_money_refuses_unicode_underscore(self):
        from menu.table_session_service import _finite_money

        for bad in (AR5, "1_0", FULLWIDTH_5):
            self.assertIsNone(_finite_money(bad), bad)
        self.assertEqual(_finite_money("5.00"), Decimal("5.00"))
        self.assertEqual(_finite_money(Decimal("5.00")), Decimal("5.00"))


class BulkRepriceSpellingTests(SimpleTestCase):
    def _patch(self, body):
        from accounts.models import User
        from menu.views import DishBulkPriceUpdateView

        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.is_active = True
        user.pk = 10
        user.is_superuser = False
        user.is_staff = False
        user.is_platform_admin = False
        user.role = User.Roles.TENANT_OWNER
        user.tenant_id = 1
        user.effective_perm_edit_menu.return_value = True
        user.Roles = User.Roles
        req = APIRequestFactory().patch(
            "/api/owner/dishes/bulk-price/", body, format="json")
        req.user = user
        req.tenant = SimpleNamespace(id=1, slug="demo")
        return DishBulkPriceUpdateView.as_view()(req)

    def test_unicode_underscore_value_refused(self):
        for bad in (AR10, "1_0", FULLWIDTH_5):
            resp = self._patch(
                {"action": "increase_percent", "value": bad,
                 "dry_run": True})
            self.assertEqual(resp.status_code, 400, bad)
