"""Heavy33 C shop/other-business fresh-gap proof tests (24 Dec 2026).

Off heavy32-integrate 06d93538. Fresh gap (named residual, now proven):
settings export/import dropped every shop field + option-group
structure, so a quote/on-request/weight/pack product round-tripped
back as a plain priced piece dish (stored price public + cart-priced,
weight sold as pieces, variant SKU/stock/absolute lost, groups
flattened). Export must carry the shop fields; import must restore
them with strict pre-wipe validation (bad shop payloads refused
before the menu delete, mirroring next14/next40/next41 lanes), and
legacy payloads without shop fields must still import as before.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from sales.views import (
    _apply_tenant_settings_import,
    _build_tenant_settings_export_payload,
)


def _ctx():
    ctx = MagicMock()
    ctx.__enter__ = lambda s: None
    ctx.__exit__ = lambda s, *a: None
    return ctx


def _shop_dish_payload(**over):
    dish = {
        "name": "Cleaner 1L", "slug": "cleaner-1l", "price": "0",
        "currency": "MAD", "selling_mode": "quote",
        "price_visibility": "on_request",
        "gallery_urls": ["https://example.com/a.jpg"],
        "attributes": {"sku": "MS-1", "brand": "Acme", "unit": "1L"},
        "tags": ["b2b"], "allergens": [],
        "is_available": False, "stock_qty": 7, "low_stock_threshold": 2,
        "cost_price": "31.50", "stock_on_confirmation": True,
        "is_demo": False, "pack_min_qty": 12, "pack_step_qty": 6,
        "unit_step": None, "min_qty": None, "weight_tolerance_pct": None,
        "availability_schedule": None,
        "option_groups": [{
            "name": "Size", "name_i18n": {}, "min_select": 1,
            "max_select": 1, "position": 0,
        }],
        "options": [{
            "name": "Carton x12", "price_delta": "0", "is_required": True,
            "max_select": 1, "position": 3, "group": 0,
            "sku": "MS-1-C12", "barcode": "6110001", "stock_qty": 4,
            "image_url": "https://example.com/c.jpg",
            "is_available": False, "price_absolute": "240.00",
            "brand": "Acme", "unit_label": "carton x12",
        }],
    }
    dish.update(over)
    return {"categories": [{"name": "Cleaning", "dishes": [dish]}]}


class SettingsExportShopFieldsTests(SimpleTestCase):
    def test_export_carries_shop_fields_and_groups(self):
        group = SimpleNamespace(
            id=11, name="Size", name_i18n={}, min_select=1,
            max_select=1, position=0)
        option = SimpleNamespace(
            name="Carton x12", name_i18n={}, price_delta=Decimal("0"),
            is_required=True, max_select=1, position=3, group_id=11,
            sku="MS-1-C12", barcode="6110001", stock_qty=4,
            image_url="https://example.com/c.jpg", is_available=False,
            price_absolute=Decimal("240.00"), brand="Acme",
            unit_label="carton x12")
        dish = SimpleNamespace(
            name="Cleaner 1L", name_i18n={}, slug="cleaner-1l",
            description="", description_i18n={}, price=Decimal("0"),
            currency="MAD", image_url="", position=0, is_published=True,
            tags=["b2b"], allergens=[], is_available=False, stock_qty=7,
            low_stock_threshold=2, cost_price=Decimal("31.50"),
            availability_schedule=None,
            attributes={"sku": "MS-1", "brand": "Acme", "unit": "1L"},
            gallery_urls=["https://example.com/a.jpg"],
            selling_mode="quote", unit_step=None, min_qty=None,
            weight_tolerance_pct=None, price_visibility="on_request",
            pack_min_qty=12, pack_step_qty=6, stock_on_confirmation=True,
            is_demo=False, stock_auto_zeroed=False,
            options=MagicMock(all=MagicMock(return_value=[option])),
            option_groups=MagicMock(all=MagicMock(return_value=[group])))
        category = SimpleNamespace(
            super_category=SimpleNamespace(slug="shop"), name="Cleaning",
            name_i18n={}, slug="cleaning", description="",
            description_i18n={}, image_url="", position=0,
            is_published=True,
            dishes=MagicMock(all=MagicMock(return_value=[dish])))
        tenant = MagicMock()
        tenant.schema_name = "tenant1"
        tenant.id = 1
        tenant.name = "Shop"
        tenant.slug = "shop"
        tenant.is_active = True
        tenant.lifecycle_status = ""
        tenant.plan = None
        tenant.domains.order_by.return_value.values_list.return_value = []
        with patch("sales.views.schema_context", return_value=_ctx()), \
                patch("sales.views.Profile") as mock_profile, \
                patch("sales.views.ProfileSerializer") as mock_ser, \
                patch("sales.views.Category") as mock_cat, \
                patch("sales.views.TableLink") as mock_table:
            mock_table.objects.order_by.return_value = []
            mock_profile.objects.get_or_create.return_value = (MagicMock(), True)
            mock_ser.return_value.data = {}
            chain = mock_cat.objects.select_related.return_value \
                .order_by.return_value.prefetch_related.return_value
            chain.__iter__ = lambda s: iter([category])
            payload = _build_tenant_settings_export_payload(tenant)
        out = payload["categories"][0]["dishes"][0]
        self.assertEqual(out["selling_mode"], "quote")
        self.assertEqual(out["price_visibility"], "on_request")
        self.assertEqual(out["gallery_urls"], ["https://example.com/a.jpg"])
        self.assertEqual(out["attributes"]["sku"], "MS-1")
        self.assertEqual(out["stock_qty"], 7)
        self.assertEqual(out["pack_min_qty"], 12)
        self.assertEqual(out["cost_price"], "31.50")
        self.assertFalse(out["is_available"])
        self.assertTrue(out["stock_on_confirmation"])
        self.assertEqual(out["option_groups"][0]["name"], "Size")
        opt = out["options"][0]
        self.assertEqual(opt["sku"], "MS-1-C12")
        self.assertEqual(opt["stock_qty"], 4)
        self.assertEqual(opt["price_absolute"], "240.00")
        self.assertEqual(opt["group"], 0)
        self.assertFalse(opt["is_available"])


class SettingsImportShopFieldsTests(SimpleTestCase):
    def _apply(self, payload):
        tenant = MagicMock()
        tenant.schema_name = "tenant1"
        tenant.id = 1
        patches = [
            patch("sales.views.transaction"),
            patch("sales.views.schema_context", return_value=_ctx()),
            patch("sales.views.get_or_create_default_super_category",
                  return_value=MagicMock(slug="default")),
            patch("sales.views.SuperCategory"),
            patch("sales.views.ComboComponent"),
            patch("sales.views.DishOption"),
            patch("sales.views.Dish"),
            patch("sales.views.Category"),
            patch("sales.views.OptionGroup", create=True),
        ]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        (mock_tx, _schema, _default_sc, mock_super, _combo,
         mock_opt, mock_dish, mock_cat, mock_group) = mocks
        mock_tx.atomic.return_value = _ctx()
        mock_super.objects.all.return_value = []
        mock_cat.objects.count.return_value = 0
        mock_dish.objects.count.return_value = 0
        mock_opt.objects.count.return_value = 0
        summary = _apply_tenant_settings_import(
            tenant=tenant, payload=payload, commit=True)
        return summary, mock_dish, mock_opt, mock_group

    def test_import_restores_shop_fields_and_group(self):
        summary, mock_dish, mock_opt, mock_group = self._apply(
            _shop_dish_payload())
        dish_kwargs = mock_dish.objects.create.call_args.kwargs
        self.assertEqual(dish_kwargs["selling_mode"], "quote")
        self.assertEqual(dish_kwargs["price_visibility"], "on_request")
        self.assertEqual(dish_kwargs["gallery_urls"],
                         ["https://example.com/a.jpg"])
        self.assertEqual(dish_kwargs["attributes"]["sku"], "MS-1")
        self.assertEqual(dish_kwargs["stock_qty"], 7)
        self.assertEqual(dish_kwargs["pack_min_qty"], 12)
        self.assertEqual(dish_kwargs["pack_step_qty"], 6)
        self.assertEqual(str(dish_kwargs["cost_price"]), "31.50")
        self.assertFalse(dish_kwargs["is_available"])
        self.assertTrue(dish_kwargs["stock_on_confirmation"])
        group_kwargs = mock_group.objects.create.call_args.kwargs
        self.assertEqual(group_kwargs["name"], "Size")
        self.assertEqual(group_kwargs["min_select"], 1)
        opt_kwargs = mock_opt.objects.create.call_args.kwargs
        self.assertEqual(opt_kwargs["sku"], "MS-1-C12")
        self.assertEqual(opt_kwargs["stock_qty"], 4)
        self.assertEqual(str(opt_kwargs["price_absolute"]), "240.00")
        self.assertFalse(opt_kwargs["is_available"])
        self.assertIs(opt_kwargs["group"],
                      mock_group.objects.create.return_value)
        self.assertEqual(summary["option_groups"], 1)

    def test_import_weight_knobs_round_trip(self):
        payload = _shop_dish_payload(
            selling_mode="weight", price_visibility="public",
            price="80.00", pack_min_qty=None, pack_step_qty=None,
            unit_step="0.250", min_qty="0.500",
            weight_tolerance_pct="10.00", option_groups=[], options=[])
        _summary, mock_dish, _opt, _group = self._apply(payload)
        kwargs = mock_dish.objects.create.call_args.kwargs
        self.assertEqual(kwargs["selling_mode"], "weight")
        self.assertEqual(str(kwargs["unit_step"]), "0.250")
        self.assertEqual(str(kwargs["min_qty"]), "0.500")
        self.assertEqual(str(kwargs["weight_tolerance_pct"]), "10.00")

    def test_legacy_payload_without_shop_fields_still_imports(self):
        payload = {"categories": [{"name": "Starters", "dishes": [
            {"name": "Soup", "price": "5",
             "options": [{"name": "Extra", "price_delta": "1"}]}]}]}
        _summary, mock_dish, mock_opt, _group = self._apply(payload)
        kwargs = mock_dish.objects.create.call_args.kwargs
        self.assertEqual(kwargs["selling_mode"], "piece")
        self.assertEqual(kwargs["price_visibility"], "public")
        self.assertIsNone(kwargs["stock_qty"])
        self.assertEqual(kwargs["gallery_urls"], [])
        opt_kwargs = mock_opt.objects.create.call_args.kwargs
        self.assertIsNone(opt_kwargs["group"])
        self.assertIsNone(opt_kwargs["price_absolute"])

    def test_bad_shop_payloads_refused_before_wipe(self):
        bad = [
            _shop_dish_payload(selling_mode="bogus"),
            _shop_dish_payload(price_visibility="secret"),
            _shop_dish_payload(gallery_urls=["https://x.example/%d.jpg" % i
                                             for i in range(9)]),
            _shop_dish_payload(gallery_urls=["javascript:alert(1)"]),
            _shop_dish_payload(attributes={"sku": "MS\n1"}),
            _shop_dish_payload(pack_min_qty=10, pack_step_qty=6),
            _shop_dish_payload(stock_qty=-1),
            _shop_dish_payload(stock_qty=True),
            _shop_dish_payload(stock_qty=2.5),
            _shop_dish_payload(selling_mode="weight", unit_step="0.250",
                               min_qty="0.300"),
            _shop_dish_payload(options=[{"name": "X", "group": 5}]),
            _shop_dish_payload(option_groups="Size"),
            _shop_dish_payload(options=[{"name": "X",
                                         "price_absolute": "-1"}]),
            _shop_dish_payload(options=[{"name": "X", "sku": "A" * 65}]),
            _shop_dish_payload(is_available="false"),
        ]
        for payload in bad:
            with self.subTest(payload=str(payload)[:80]):
                tenant = MagicMock()
                tenant.schema_name = "tenant1"
                tenant.id = 1
                with patch("sales.views.Dish") as mock_dish:
                    with self.assertRaises(ValueError):
                        _apply_tenant_settings_import(
                            tenant=tenant, payload=payload, commit=True)
                mock_dish.objects.all.return_value.delete.assert_not_called()
