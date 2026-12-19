"""Direct-checkout legacy 0-fee guard (16 Dec 2026).

An already-published legacy tenant with delivery_enabled=True but pricing
never configured (fresh-profile defaults: flat/base/per-km all 0) used to
charge delivery fee 0 at full-POS direct checkout -- silent free delivery.
Now delivery-only is refused with 400 ``delivery_fee_unconfigured`` (the
same code as the publish warning) at BOTH order-creation entries
(PlaceOrderView + MarketplacePlaceOrderView; staff/POS-created delivery
orders share PlaceOrderView and have no manual fee, so they take the same
guard). Pickup/dine-in are untouched, configured tenants (incl. guest COD
and free-over with a configured base fee) are byte-identical, and the
WhatsApp handoff stays fee-pending (covered in
test_integration_delivery_sample_2026_12_15).

SimpleTestCase + mocks (no DB), harness mirrors test_place_order_view.py
and test_a4_marketplace_cod.py. Run with DJANGO_DEBUG=True.
"""
import sys
from contextlib import contextmanager
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import Customer
from accounts.views import MarketplacePlaceOrderView
from menu.views import PlaceOrderView

import menu.models as _REAL_MENU_MODELS
import menu.order_service as _ORDER_SERVICE


def _assert_menu_models_real():
    """No fake menu.models reference may leak past a marketplace test."""
    assert sys.modules["menu.models"] is _REAL_MENU_MODELS
    assert not hasattr(_ORDER_SERVICE, "Order")


def _profile(**over):
    base = dict(
        is_menu_published=True,
        is_menu_temporarily_disabled=False,
        is_open=True,
        delivery_enabled=True,
        delivery_provider="own",
        own_rider_name="Rider",
        own_rider_phone="0612345678",
        platform_delivery_enabled=False,
        delivery_fee=Decimal("0"),
        delivery_base_fee=Decimal("0"),
        delivery_per_km=Decimal("0"),
        delivery_free_over=Decimal("0"),
        delivery_minimum_order=Decimal("0"),
        delivery_radius_km=None,
        lat=None,
        lng=None,
        guest_cod_enabled=True,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _dish(slug="burger", price="10.00"):
    d = MagicMock()
    d.slug = slug
    d.name = "Burger"
    d.price = Decimal(price)
    d.currency = "MAD"
    d.stock_qty = None
    d.category = MagicMock()
    d.category.course = 0
    d.category.station = ""
    d.combo_components.all.return_value = []
    return d


def _customer(wallet="1000"):
    c = Customer(
        id=7,
        phone_verified=True,
        email_verified=False,
        google_sub=None,
        phone="+212612345678",
        name="Alice",
        wallet_balance=Decimal(wallet),
    )
    c.save = MagicMock()
    c.loyalty_points = 0
    return c


DELIVERY_PAYLOAD = {
    "items": [{"slug": "burger", "qty": 1}],
    "fulfillment_type": "delivery",
    "delivery_address": "123 Main St",
    "delivery_landmark": "Near the pharmacy",
    "delivery_location_url": "https://maps.example.com/place/123",
}

GUEST_COD_PAYLOAD = {
    **DELIVERY_PAYLOAD,
    "payment_method": "cash",
    "guest_cod": True,
    "customer_name": "Guest Diner",
    "customer_phone": "+212612345678",
}


class PlaceOrderDeliveryFeeGuardTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PlaceOrderView.as_view()
        _closure = patch("menu.views.is_closure_date", return_value=False)
        _closure.start()
        self.addCleanup(_closure.stop)

    def _run(self, *, profile, payload, principal=None):
        """Drive PlaceOrderView with the order pipeline mocked; returns
        (response, order_mock) so tests can assert create kwargs / no create."""
        req = self.factory.post("/api/place-order/", payload, format="json")
        req.tenant = SimpleNamespace(
            id=1, name="Demo",
            plan=SimpleNamespace(can_checkout=True, can_whatsapp_order=True),
        )
        req.session = {}
        if principal is not None:
            force_authenticate(req, user=principal)

        mock_order = MagicMock()
        mock_order.order_number = "ORD-FEE1"
        mock_order.status = "pending"
        mock_order.total = Decimal("10.00")
        mock_order.delivery_fee = Decimal("0")
        mock_order.tip_amount = Decimal("0")
        mock_order.wallet_amount_paid = Decimal("0")
        mock_order.currency = "MAD"
        mock_order.estimated_ready_minutes = None
        mock_order.points_earned = 0
        mock_order.loyalty_discount = Decimal("0")
        mock_order.redeemed_loyalty_points = 0
        mock_order.scheduled_for = None
        mock_order.confirmation_state = "none"
        mock_order.is_guest_cod = False

        fake_wallet_tx = MagicMock()
        fake_wallet_tx.amount = Decimal("1000.00")

        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=None)
        cm.__exit__ = MagicMock(return_value=False)

        with patch("menu.views.Profile.objects") as profile_mock, \
                patch("menu.views.Dish.objects") as dish_mock, \
                patch("menu.views.DishOption.objects") as opt_mock, \
                patch("menu.views.Promotion.objects") as promo_mock, \
                patch("menu.views.Order.objects") as order_mock, \
                patch("menu.views.OrderItem.objects"), \
                patch("menu.views._generate_order_number", return_value="ORD-FEE1"), \
                patch("menu.views.transaction") as tx_mock, \
                patch("accounts.wallet_service.debit_wallet",
                      return_value=fake_wallet_tx), \
                patch("menu.guest_cod.check_guest_cod", return_value=None), \
                patch("menu.guest_cod.lock_guest_cod", return_value=None):
            profile_mock.filter.return_value.first.return_value = profile
            dish_mock.filter.return_value.select_related.return_value \
                .prefetch_related.return_value = [_dish()]
            opt_mock.filter.return_value.select_related.return_value = []
            promo_mock.filter.return_value = []
            order_mock.create.return_value = mock_order
            order_mock.filter.return_value.first.return_value = None
            tx_mock.atomic.return_value = cm
            resp = self.view(req)
        return resp, order_mock

    def test_legacy_unconfigured_delivery_refused_no_order(self):
        resp, order_mock = self._run(
            profile=_profile(), payload=DELIVERY_PAYLOAD, principal=_customer())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "delivery_fee_unconfigured")
        order_mock.create.assert_not_called()

    def test_same_tenant_pickup_succeeds_fee_zero(self):
        payload = {"items": [{"slug": "burger", "qty": 1}],
                   "fulfillment_type": "pickup"}
        resp, order_mock = self._run(
            profile=_profile(), payload=payload, principal=_customer())
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_mock.create.call_args.kwargs
        self.assertEqual(kwargs["delivery_fee"], Decimal("0"))
        self.assertEqual(kwargs["total"], Decimal("10.00"))

    def test_configured_fee_delivery_charged_in_total(self):
        resp, order_mock = self._run(
            profile=_profile(delivery_fee=Decimal("15")),
            payload=DELIVERY_PAYLOAD, principal=_customer())
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_mock.create.call_args.kwargs
        self.assertEqual(kwargs["delivery_fee"], Decimal("15.00"))
        self.assertEqual(kwargs["total"], Decimal("25.00"))

    def test_guest_cod_configured_delivery_succeeds_unchanged(self):
        resp, order_mock = self._run(
            profile=_profile(delivery_fee=Decimal("15")),
            payload=GUEST_COD_PAYLOAD)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_mock.create.call_args.kwargs
        self.assertEqual(kwargs["delivery_fee"], Decimal("15.00"))
        self.assertEqual(kwargs["total"], Decimal("25.00"))
        self.assertTrue(kwargs["is_guest_cod"])

    def test_guest_cod_unconfigured_delivery_refused_no_order(self):
        resp, order_mock = self._run(
            profile=_profile(), payload=GUEST_COD_PAYLOAD)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "delivery_fee_unconfigured")
        order_mock.create.assert_not_called()

    def test_free_over_with_configured_base_still_works(self):
        # Configured fee + free-over threshold met: fee 0 is intentional.
        resp, order_mock = self._run(
            profile=_profile(delivery_fee=Decimal("15"),
                             delivery_free_over=Decimal("5")),
            payload=DELIVERY_PAYLOAD, principal=_customer())
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        kwargs = order_mock.create.call_args.kwargs
        self.assertEqual(kwargs["delivery_fee"], Decimal("0.00"))
        self.assertEqual(kwargs["total"], Decimal("10.00"))


class _FakeDNE(Exception):
    pass


@contextmanager
def _inject_module(name, module):
    original = sys.modules.get(name)
    sys.modules[name] = module
    try:
        yield
    finally:
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original


class MarketplaceDeliveryFeeGuardTests(SimpleTestCase):
    """The second order-creation entry takes the same guard."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = MarketplacePlaceOrderView.as_view()
        cache.clear()
        self.addCleanup(_assert_menu_models_real)

    def test_marketplace_unconfigured_delivery_refused_no_order(self):
        profile = MagicMock()
        profile.is_menu_published = True
        profile.menu_only_mode = False
        profile.delivery_enabled = True
        profile.delivery_fee = Decimal("0")
        profile.delivery_base_fee = Decimal("0")
        profile.delivery_per_km = Decimal("0")
        profile.delivery_free_over = Decimal("0")
        profile.delivery_minimum_order = Decimal("0")
        profile.guest_cod_enabled = True
        profile.delivery_provider = "own"
        profile.own_rider_name = "Rider"
        profile.own_rider_phone = "0612345678"
        profile.platform_delivery_enabled = False
        profile.account_required_pickup_delivery = False
        profile.lat = None
        profile.lng = None

        dish = _dish()
        order_cls = MagicMock()
        order_cls.objects.filter.return_value.first.return_value = None
        dish_cls = MagicMock()
        dish_qs = MagicMock()
        dish_qs.select_related.return_value = dish_qs
        dish_qs.prefetch_related.return_value = [dish]
        dish_cls.objects.filter.return_value = dish_qs
        promo_cls = MagicMock()
        promo_cls.objects.filter.return_value.order_by.return_value = []
        fake_menu = MagicMock()
        fake_menu.Dish = dish_cls
        fake_menu.DishOption = MagicMock()
        fake_menu.DishOption.objects.filter.return_value \
            .select_related.return_value = []
        fake_menu.Order = order_cls
        fake_menu.OrderItem = MagicMock()
        fake_menu.Promotion = promo_cls

        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        @contextmanager
        def _sc(*args, **kwargs):
            yield

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "delivery",
            "payment_method": "cash",
            "guest_cod": True,
            "customer_name": "Guest Diner",
            "customer_phone": "+212612345678",
            "delivery_address": "Rue Test",
            "delivery_landmark": "Near the pharmacy",
        }
        req = self.factory.post("/api/marketplace/order/", payload, format="json")
        req.session = {}

        with patch("tenancy.models.Tenant") as mock_tenant, \
                patch("django_tenants.utils.schema_context", _sc), \
                patch("tenancy.models.Profile") as mock_profile_cls, \
                patch("accounts.views._compute_is_open_now", return_value=True), \
                patch("menu.views._profile_now", return_value=None), \
                patch("menu.pricing.get_active_happy_hours", return_value=[]), \
                patch("menu.pricing.effective_unit_price",
                      side_effect=lambda d, hh: (d.price, None)):
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            mock_profile_cls.objects.filter.return_value.first.return_value = profile
            with _inject_module("menu.models", fake_menu):
                resp = self.view(req)

        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "delivery_fee_unconfigured")
        order_cls.objects.create.assert_not_called()
