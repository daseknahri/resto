"""
A4 — Marketplace trusted-customer cash-on-handover (COD).

Mirrors the direct PlaceOrderView COD flow (menu/views.py) on the marketplace
path (accounts.views.MarketplacePlaceOrderView + MarketplaceMenuView).

Covered:
  * a COD-eligible customer who chooses cash on a marketplace pickup/delivery
    order places UNPAID with NO wallet deduction (bypasses the prepay gate);
  * a NON-eligible customer choosing cash still hits the wallet requirement
    (402 wallet_insufficient when the balance is short);
  * a scheduled order ignores cash and stays prepaid (402 when wallet short);
  * the marketplace menu payload exposes cod_eligible (heavy53 C:
    the owner cod_enabled toggle no longer ships publicly).

All tests are unit-level (SimpleTestCase + mocks — no real DB or schema switch).
The view imports its models at function scope INSIDE schema_context, so we inject
fakes through sys.modules (same technique as test_directory_marketplace_views.py).
"""
import sys
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.views import MarketplacePlaceOrderView, MarketplaceMenuView

import menu.models as _REAL_MENU_MODELS
import menu.order_service as _ORDER_SERVICE


# R11-12 - cross-file pollution (test-only). _run_order injects a fake
# menu.models into sys.modules while the marketplace view runs. The view
# imports menu.order_service function-locally, and order_service binds
# `from menu.models import Order` at ITS module level - so the FIRST import
# under the fake captured the fake Order permanently. PlaceOrderView's
# prepay gate then read Order.FulfillmentType off the fake, requires_prepay
# went False, and the wallet 402/403s never fired (the view ran on into
# transaction.atomic() and died with DatabaseOperationForbidden in
# SimpleTestCase). a4 was patched by pre-importing order_service at
# collection, but test_a5_commission (same injection, no pre-import)
# still poisoned chunk 1 in Dec 2026. Root fix: order_service compares
# fulfillment by VALUE and binds no Order at all; the addCleanup guard
# below pins sys.modules identity + that no-Order invariant.
# (sys.modules['menu.models'] itself restores correctly, and the cache is
# not the mechanism - the class bisection + identity probe proved it:
# COD class pollutes, birthday class pollutes, menu-exposure class is
# clean, and menu.order_service.Order was the fake MagicMock after a4.)


def _assert_menu_models_real():
    """R11-12 cleanup guard: no fake menu.models reference may leak past a test."""
    assert sys.modules["menu.models"] is _REAL_MENU_MODELS, (
        "sys.modules['menu.models'] is not the real module after the test"
    )
    # Chunk-pollution fix 14 Dec 2026: order_service no longer binds
    # menu.models.Order at all (fulfillment compared by value), so there
    # is no Order identity left to poison. Pin that invariant instead.
    assert not hasattr(_ORDER_SERVICE, "Order"), (
        "menu.order_service must not bind menu.models.Order"
    )


# ── Helpers ───────────────────────────────────────────────────────────────────

class _FakeDNE(Exception):
    """Stand-in for Model.DoesNotExist so the view's except clause works."""


def _anon():
    u = MagicMock()
    u.is_authenticated = False
    return u


def _sc_mock():
    """schema_context replacement that does nothing (no DB switch)."""
    @contextmanager
    def _inner(*args, **kwargs):
        yield
    return _inner


def _profile(cod_enabled=True):
    p = MagicMock()
    p.is_menu_published = True
    p.menu_only_mode = False  # menu-only gate (14 Dec): MagicMock attr is truthy
    p.account_required_pickup_delivery = False  # Product1: MagicMock attr is truthy
    p.delivery_provider = "own"
    p.cod_enabled = cod_enabled
    p.cod_min_paid_orders = 3
    # Confirmation-COD lane (21 Dec 2026) keys off guest_cod_enabled; a bare
    # MagicMock attr is truthy, so default it OFF — guest/confirmation tests
    # opt in explicitly.
    p.guest_cod_enabled = False
    p.guest_cod_max_total = None
    # Trusted-COD guards (21 Dec 2026): bare MagicMock attrs coerce to 1,
    # which would block/rate-limit every trusted order in these unit tests.
    p.cod_max_total = Decimal("1000.00")
    p.cod_max_orders_per_customer_per_day = 10
    p.guest_cod_no_show_block_threshold = 3
    # No distance pricing / not delivery in these tests → flat path not exercised.
    p.lat = None
    p.lng = None
    return p


def _dish(slug="burger", price="10.00", currency="MAD", stock_qty=None):
    d = MagicMock()
    d.slug = slug
    d.name = "Burger"
    d.price = Decimal(price)
    d.currency = currency
    d.stock_qty = stock_qty  # None = unlimited (explicit so MagicMock isn't truthy)
    d.category = MagicMock()
    d.category.course = 0
    d.combo_components.all.return_value = []
    return d


def _customer(cid=7, wallet="0"):
    """A real (unsaved) Customer principal — RISK IDENTITY-1: MarketplacePlaceOrderView
    now reads the linked customer via customer_or_none(request.user), which duck-types on
    the model class name, so a MagicMock no longer passes."""
    from accounts.models import Customer
    c = Customer(
        id=cid,
        wallet_balance=Decimal(wallet),
        name="Repeat Diner",
        phone="+212600000000",
        loyalty_points=0,
    )
    c.save = MagicMock()
    return c


def _fake_menu_models(dish):
    """A fake menu.models module exposing only what the order path imports."""
    order_cls = MagicMock()
    order_cls.objects.filter.return_value.first.return_value = None  # no idempotent replay
    order_cls.objects.filter.return_value.exists.return_value = False  # order-number loop

    dish_cls = MagicMock()
    dish_qs = MagicMock()
    dish_qs.select_related.return_value = dish_qs
    dish_qs.prefetch_related.return_value = [dish]
    dish_cls.objects.filter.return_value = dish_qs
    dish_cls.objects.select_for_update.return_value.filter.return_value = []

    promo_cls = MagicMock()
    promo_cls.objects.filter.return_value.order_by.return_value = []

    do_cls = MagicMock()
    do_cls.objects.filter.return_value.select_related.return_value = []

    m = MagicMock()
    m.Dish = dish_cls
    m.DishOption = do_cls
    m.Order = order_cls
    m.OrderItem = MagicMock()
    m.Promotion = promo_cls
    return m, order_cls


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


# ── MarketplacePlaceOrderView — COD ───────────────────────────────────────────

class MarketplaceCodPlaceOrderTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = MarketplacePlaceOrderView.as_view()
        # R11-12: the menu cache is process-global (same reason the menu
        # exposure class clears it); the cleanup pins that no fake
        # menu.models reference leaks past the test (see the note above).
        cache.clear()
        self.addCleanup(_assert_menu_models_real)

    def _post(self, data, customer=None):
        req = self.factory.post("/api/marketplace/order/", data, format="json")
        # RISK IDENTITY-1: MarketplacePlaceOrderView reads the linked customer from
        # request.user (customer_or_none). force_authenticate the principal instead of
        # hand-setting request.session (which triggers the auth class's DB lookup here).
        req.session = {}
        if customer is not None:
            force_authenticate(req, user=customer)
        return self.view(req)

    def _run_order(self, *, cod_eligible, profile, customer, payload, created_order=None, loyalty_cfg=None):
        """Drive a marketplace order through the schema_context block with the menu
        models + Customer + transaction mocked. Returns (response, order_cls, wtx_cls).

        loyalty_cfg: when given, the fake menu.models LoyaltyConfig returns it
        (R9-20 birthday tests drive the loyalty grant block through here)."""
        dish = _dish()
        fake_menu, order_cls = _fake_menu_models(dish)
        if created_order is not None:
            order_cls.objects.create.return_value = created_order
        if loyalty_cfg is not None:
            fake_menu.LoyaltyConfig.objects.filter.return_value.first.return_value = loyalty_cfg

        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        wtx_cls = MagicMock()

        cm = MagicMock()
        cm.__enter__ = MagicMock(return_value=None)
        cm.__exit__ = MagicMock(return_value=False)

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_mock()), \
                    patch("tenancy.models.Profile") as mock_profile_cls, \
                    patch("accounts.views.Customer") as mock_cust_cls, \
                    patch("accounts.models.WalletTransaction", wtx_cls), \
                    patch("django.db.transaction.atomic", return_value=cm), \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("menu.views._cod_eligible", return_value=cod_eligible), \
                    patch("menu.views._profile_now", return_value=None), \
                    patch("menu.pricing.get_active_happy_hours", return_value=[]), \
                    patch("menu.pricing.effective_unit_price",
                          side_effect=lambda d, hh: (d.price, None)):
                mock_profile_cls.objects.filter.return_value.first.return_value = profile
                mock_cust_cls.DoesNotExist = _FakeDNE
                mock_cust_cls.objects.get.return_value = customer
                # locked customer fetch inside the wallet-deduction block
                mock_cust_cls.objects.select_for_update.return_value.get.return_value = customer
                with _inject_module("menu.models", fake_menu):
                    resp = self._post(payload, customer=customer)
        return resp, order_cls, wtx_cls

    def test_cod_eligible_cash_pickup_places_unpaid_no_wallet_deduction(self):
        """A trusted (COD-eligible) customer choosing cash on a marketplace pickup
        order places without wallet prepayment: not blocked by the prepay gate, the
        order is created UNPAID, and NO wallet transaction is recorded."""
        profile = _profile(cod_enabled=True)
        customer = _customer(cid=7, wallet="0")  # no wallet funds, but COD-eligible

        created_order = MagicMock()
        created_order.order_number = "ORD-COD1"
        created_order.status = "pending"
        created_order.total = Decimal("10.00")
        created_order.delivery_fee = Decimal("0")
        created_order.currency = "MAD"
        created_order.wallet_amount_paid = Decimal("0")
        created_order.scheduled_for = None

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
        }

        resp, order_cls, wtx_cls = self._run_order(
            cod_eligible=True, profile=profile, customer=customer, payload=payload,
            created_order=created_order,
        )

        # Full happy path ran (order created) — not blocked by the prepay gate.
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertNotIn(resp.data.get("code"), ("auth_required", "wallet_insufficient"))
        self.assertEqual(resp.data["wallet_amount_paid"], "0")

        # COD order must NOT debit the wallet (no PAYMENT transaction recorded).
        self.assertFalse(
            wtx_cls.objects.create.called,
            "COD order must not record a wallet PAYMENT transaction",
        )

        # The view settles PAID only inside the wallet/zero-total branch via
        # save(update_fields=["payment_status", "paid_at"]). For a COD order that
        # branch is skipped, so the order keeps its default PENDING state.
        _paid_saves = [
            c for c in created_order.save.call_args_list
            if c.kwargs.get("update_fields") == ["payment_status", "paid_at"]
        ]
        self.assertEqual(_paid_saves, [], "COD order must not be settled PAID at placement")

    def test_guest_cash_pickup_places_awaiting_call(self):
        """Guest COD parity: signed-out cash order places awaiting_call, unpaid."""
        profile = _profile(cod_enabled=True)
        profile.guest_cod_enabled = True
        created_order = MagicMock()
        created_order.order_number = "ORD-GUEST1"
        created_order.status = "pending"
        created_order.total = Decimal("10.00")
        created_order.delivery_fee = Decimal("0")
        created_order.currency = "MAD"
        created_order.wallet_amount_paid = Decimal("0")
        created_order.scheduled_for = None
        created_order.confirmation_state = "awaiting_call"
        created_order.is_guest_cod = True
        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
            "guest_cod": True,
            "customer_name": "Guest Diner",
            "customer_phone": "+212600971099",
        }
        with patch("menu.guest_cod.check_guest_cod", return_value=None):
            resp, order_cls, _wtx = self._run_order(
                cod_eligible=False, profile=profile, customer=None, payload=payload,
                created_order=created_order,
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["confirmation_state"], "awaiting_call")
        self.assertTrue(resp.data["is_guest_cod"])
        create_kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(create_kwargs["confirmation_state"], "awaiting_call")
        self.assertTrue(create_kwargs["is_guest_cod"])

    def test_signed_in_untrusted_cash_places_awaiting_call(self):
        """21 Dec 2026 P0: signed-in but not COD-trusted + guest COD enabled
        → confirmation lane (awaiting_call, unpaid), not wallet_insufficient."""
        profile = _profile(cod_enabled=True)
        profile.guest_cod_enabled = True
        profile.guest_cod_max_total = Decimal("200.00")
        customer = _customer(cid=7, wallet="0")
        created_order = MagicMock()
        created_order.order_number = "ORD-CONF1"
        created_order.status = "pending"
        created_order.total = Decimal("10.00")
        created_order.delivery_fee = Decimal("0")
        created_order.currency = "MAD"
        created_order.wallet_amount_paid = Decimal("0")
        created_order.scheduled_for = None
        created_order.confirmation_state = "awaiting_call"
        created_order.is_guest_cod = False
        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
        }
        with patch("menu.guest_cod.check_guest_cod", return_value=None) as mock_guard:
            resp, order_cls, _wtx = self._run_order(
                cod_eligible=False, profile=profile, customer=customer,
                payload=payload, created_order=created_order,
            )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["confirmation_state"], "awaiting_call")
        create_kwargs = order_cls.objects.create.call_args.kwargs
        self.assertEqual(create_kwargs["confirmation_state"], "awaiting_call")
        self.assertFalse(create_kwargs["is_guest_cod"])
        # Guard ran with the signed-in customer's phone + the guest cap.
        self.assertTrue(mock_guard.called)
        guard_kwargs = mock_guard.call_args.kwargs
        self.assertEqual(guard_kwargs["phone"], customer.phone)

    def test_signed_in_untrusted_cash_guard_rejection_is_429(self):
        profile = _profile(cod_enabled=True)
        profile.guest_cod_enabled = True
        profile.guest_cod_max_total = Decimal("5.00")  # below the 10.00 total
        customer = _customer(cid=7, wallet="0")
        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
        }
        with patch("menu.guest_cod.check_guest_cod",
                   return_value="Order total exceeds the cash limit."):
            resp, _o, _w = self._run_order(
                cod_eligible=False, profile=profile, customer=customer,
                payload=payload,
            )
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn("cash limit", str(resp.data))

    def test_guest_delivery_without_cash_still_requires_signin(self):
        profile = _profile(cod_enabled=True)
        profile.guest_cod_enabled = True
        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "delivery",
            "delivery_address": "Rue Test",
        }
        resp, _o, _w = self._run_order(
            cod_eligible=False, profile=profile, customer=None, payload=payload,
        )
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "auth_required")

    def test_cash_without_cod_eligibility_still_requires_wallet(self):
        """Choosing cash when NOT COD-eligible falls back to the wallet prepay gate:
        402 wallet_insufficient when the balance is short."""
        profile = _profile(cod_enabled=True)  # owner enabled COD, but customer not trusted yet
        customer = _customer(cid=7, wallet="2.00")  # < 10.00 total

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
        }
        resp, _order_cls, _wtx = self._run_order(
            cod_eligible=False, profile=profile, customer=customer, payload=payload,
        )
        self.assertEqual(resp.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        self.assertEqual(resp.data["code"], "wallet_insufficient")

    def test_scheduled_cash_order_ignores_cod_stays_prepaid(self):
        """A scheduled (advance) order ignores cash-on-handover and stays prepaid:
        even a COD-eligible customer hits the wallet gate (402 when the balance is short)."""
        profile = _profile(cod_enabled=True)
        customer = _customer(cid=7, wallet="2.00")  # < 10.00 total

        dish = _dish()
        fake_menu, _order_cls = _fake_menu_models(dish)

        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
            "scheduled_for": "2026-06-20T12:00:00+00:00",
        }

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_mock()), \
                    patch("tenancy.models.Profile") as mock_profile_cls, \
                    patch("accounts.views.Customer") as mock_cust_cls, \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("menu.views._cod_eligible", return_value=True), \
                    patch("menu.views._profile_now", return_value=None), \
                    patch("menu.views._validate_scheduled_for",
                          side_effect=lambda prof, ft, dt: (dt, None)), \
                    patch("menu.pricing.get_active_happy_hours", return_value=[]), \
                    patch("menu.pricing.effective_unit_price",
                          side_effect=lambda d, hh: (d.price, None)):
                mock_profile_cls.objects.filter.return_value.first.return_value = profile
                mock_cust_cls.DoesNotExist = _FakeDNE
                mock_cust_cls.objects.get.return_value = customer
                with _inject_module("menu.models", fake_menu):
                    resp = self._post(payload, customer=customer)

        # Scheduled → cash ignored → wallet gate applies → short balance → 402.
        self.assertEqual(resp.status_code, status.HTTP_402_PAYMENT_REQUIRED)
        self.assertEqual(resp.data["code"], "wallet_insufficient")


# ── MarketplacePlaceOrderView — birthday bonus uses the tenant-local date (R9-20) ──

def _fixed_dt_cls(fixed_utc):
    """datetime subclass whose now(tz) projects a FIXED UTC instant into the
    asked tz — lets tenant_local_now return a deterministic tenant-local now."""
    import datetime as _dm

    class _FixedDt(_dm.datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fixed_utc.replace(tzinfo=None)
            return fixed_utc.astimezone(tz)

    return _FixedDt


class MarketplaceBirthdayBonusTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = MarketplacePlaceOrderView.as_view()
        # R11-12: the menu cache is process-global (same reason the menu
        # exposure class clears it); the cleanup pins that no fake
        # menu.models reference leaks past the test (see the note above).
        cache.clear()
        self.addCleanup(_assert_menu_models_real)

    def _post(self, data, customer=None):
        req = self.factory.post("/api/marketplace/order/", data, format="json")
        req.session = {}
        if customer is not None:
            force_authenticate(req, user=customer)
        return self.view(req)

    def _run_birthday_order(self, birthday):
        """Drive a COD cash pickup for a customer born on `birthday`.

        Returns (resp, order_cls). The loyalty config grants a 50-point
        birthday bonus."""
        import datetime as _dt
        from datetime import timezone as _utc
        from types import SimpleNamespace

        profile = _profile(cod_enabled=True)
        profile.timezone = "Europe/Paris"
        customer = _customer(cid=7, wallet="0")
        customer.birthday = birthday
        customer.loyalty_points = 0
        customer.lifetime_loyalty_points = 0

        created_order = MagicMock()
        created_order.order_number = "ORD-MKT-BDAY"
        created_order.status = "pending"
        created_order.total = Decimal("10.00")
        created_order.delivery_fee = Decimal("0")
        created_order.currency = "MAD"
        created_order.wallet_amount_paid = Decimal("0")
        created_order.scheduled_for = None

        cfg = SimpleNamespace(
            enabled=True, points_per_unit=0, tier_enabled=False,
            first_order_bonus_points=0, birthday_bonus_points=50,
        )
        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "payment_method": "cash",
        }
        fixed = _dt.datetime(2026, 11, 29, 23, 30, tzinfo=_utc.utc)  # = Nov 30 00:30 Paris
        with patch("datetime.datetime", _fixed_dt_cls(fixed)):
            resp, order_cls, _wtx = MarketplaceCodPlaceOrderTests._run_order(
                self, cod_eligible=True, profile=profile, customer=customer,
                payload=payload, created_order=created_order, loyalty_cfg=cfg,
            )
        return resp, order_cls

    def _birthday_granted(self, order_cls):
        """True iff the order was stamped with the birthday bonus grant."""
        for call in order_cls.objects.filter.return_value.update.call_args_list:
            if call.kwargs.get("birthday_bonus_points_granted") == 50:
                return True
        return False

    def test_birthday_bonus_grants_on_tenant_local_birthday(self):
        """R9-20: at 23:30 UTC the UTC date is Nov 29 but the Paris local date
        is Nov 30 — a customer born Nov 30 must get the birthday bonus."""
        from datetime import date as _date

        resp, order_cls = self._run_birthday_order(_date(1990, 11, 30))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            self._birthday_granted(order_cls),
            "birthday bonus must grant on the tenant-local birthday",
        )

    def test_birthday_bonus_does_not_grant_on_utc_date_only(self):
        """R9-20 control: a customer born Nov 29 (the UTC date, not the local
        one) must NOT get the bonus at 23:30 UTC on Nov 29."""
        from datetime import date as _date

        resp, order_cls = self._run_birthday_order(_date(1990, 11, 29))
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertFalse(
            self._birthday_granted(order_cls),
            "birthday bonus must not grant on the UTC date alone",
        )


# ── MarketplacePlaceOrderView — scheduling on a holiday / closure date ────────

class MarketplaceScheduledClosureDateTests(SimpleTestCase):
    """The marketplace reuses menu.views._validate_scheduled_for for advance orders, so a
    requested time on an owner-declared closure date must be refused here too (the live
    ASAP gate is skipped for scheduled orders by design — this is the only server check)."""

    def test_scheduled_order_on_a_closure_date_is_rejected(self):
        from datetime import timedelta
        from django.utils import timezone

        customer = _customer(cid=7, wallet="100.00")
        fake_menu, _order_cls = _fake_menu_models(_dish())

        tenant = MagicMock()
        tenant.id = 1
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        payload = {
            "restaurant": "bistro",
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "pickup",
            "scheduled_for": (timezone.now() + timedelta(days=2)).isoformat(),
        }

        factory = APIRequestFactory()
        req = factory.post("/api/marketplace/order/", payload, format="json")
        req.session = {}
        force_authenticate(req, user=customer)

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_mock()), \
                    patch("tenancy.models.Profile") as mock_profile_cls, \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("menu.views.is_closure_date", return_value=True) as closure:
                mock_profile_cls.objects.filter.return_value.first.return_value = _profile()
                with _inject_module("menu.models", fake_menu):
                    resp = MarketplacePlaceOrderView.as_view()(req)

        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "schedule_closed")
        closure.assert_called_once()


# ── MarketplaceMenuView — eligibility exposure ────────────────────────────────

class MarketplaceMenuCodExposureTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = MarketplaceMenuView.as_view()
        # MarketplaceMenuView now caches its anonymous body under mkt_menu:v1:{slug}. Clear
        # the process-global cache so each test builds fresh (both tests use slug "bistro").
        cache.clear()
        self.addCleanup(_assert_menu_models_real)

    def _get(self, slug="bistro", customer_id=None):
        from accounts.models import Customer
        req = self.factory.get(f"/api/marketplace/menu/{slug}/")
        # RISK IDENTITY-1: COD eligibility now reads customer_or_none(request.user),
        # hydrated by CustomerSessionAuthentication. force_authenticate a real Customer
        # principal instead of hand-setting the session id (which would trigger the auth
        # class's DB lookup on this no-DB SimpleTestCase).
        req.session = {}
        if customer_id is not None:
            force_authenticate(req, user=Customer(id=customer_id))
        return self.view(req, slug=slug)

    def _run(self, *, cod_enabled, cod_eligible, customer_id):
        """Drive MarketplaceMenuView with an empty menu but a published profile."""
        tenant = MagicMock()
        tenant.slug = "bistro"
        tenant.name = "Bistro"
        tenant.schema_name = "bistro"

        profile = MagicMock()
        profile.is_menu_published = True
        profile.menu_only_mode = False  # menu-only gate (14 Dec): MagicMock attr is truthy
        profile.cod_enabled = cod_enabled
        profile.cod_min_paid_orders = 3
        # plain string-ish attrs the response serializes
        profile.tagline = ""
        profile.logo_url = ""
        profile.cuisine_type = ""
        profile.city = ""
        profile.address = ""
        profile.phone = ""
        profile.delivery_enabled = False
        profile.delivery_fee = "0"
        profile.delivery_base_fee = "0"
        profile.delivery_per_km = "0"
        profile.delivery_free_over = "0"
        profile.delivery_radius_km = None
        profile.delivery_minimum_order = "0"
        profile.lat = None
        profile.lng = None
        profile.price_tier = 1
        profile.tags = []
        # The response body is now cached (LocMemCache pickles on set), so every attribute
        # the payload serializes must be a concrete PICKLABLE value — not an auto-created
        # MagicMock. Set the remaining fields the cache would otherwise choke on.
        profile.business_type = "restaurant"
        profile.currency = "MAD"
        profile.business_hours_schedule = {}
        profile.is_menu_temporarily_disabled = False
        profile.rating_avg = None
        profile.rating_count = 0

        dish_cls = MagicMock()
        dish_qs = MagicMock()
        dish_qs.select_related.return_value = dish_qs
        dish_qs.prefetch_related.return_value = dish_qs
        dish_qs.order_by.return_value = []
        dish_cls.objects.filter.return_value = dish_qs

        lc_cls = MagicMock()
        lc_cls.objects.filter.return_value.first.return_value = None

        rating_cls = MagicMock()
        rating_cls.objects.aggregate.return_value = {"avg": None, "cnt": 0}
        rating_cls.objects.filter.return_value.order_by.return_value.__getitem__ = \
            lambda s, k: []

        fake_menu = MagicMock()
        fake_menu.SuperCategory = MagicMock()
        fake_menu.Category = MagicMock()
        fake_menu.Dish = dish_cls
        fake_menu.OptionGroup = MagicMock()
        fake_menu.LoyaltyConfig = lc_cls
        fake_menu.Rating = rating_cls

        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_mock()), \
                    patch("tenancy.models.Profile", MagicMock(
                        objects=MagicMock(
                            filter=MagicMock(return_value=MagicMock(
                                first=MagicMock(return_value=profile)))))), \
                    patch("accounts.views._compute_is_open_now", return_value=True), \
                    patch("menu.views._cod_eligible", return_value=cod_eligible), \
                    patch("menu.views._profile_now", return_value=None), \
                    patch("menu.pricing.get_active_happy_hours", return_value=[]):
                with _inject_module("menu.models", fake_menu):
                    # Flash-sale batch lookup (public schema) — return nothing.
                    optin_m = MagicMock()
                    optin_m.objects.filter.return_value.values_list.return_value = []
                    fs_m = MagicMock()
                    fs_m.objects.filter.return_value = []
                    with patch("accounts.models.PlatformFlashSaleOptIn", optin_m), \
                            patch("accounts.models.PlatformFlashSale", fs_m):
                        return self._get(customer_id=customer_id)

    def test_menu_payload_includes_cod_fields_eligible(self):
        resp = self._run(cod_enabled=True, cod_eligible=True, customer_id=7)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # Heavy53 C: owner cod_enabled toggle no longer ships.
        self.assertNotIn("cod_enabled", resp.data)
        self.assertIn("cod_eligible", resp.data)
        self.assertTrue(resp.data["cod_eligible"])

    def test_menu_payload_cod_fields_false_when_disabled(self):
        resp = self._run(cod_enabled=False, cod_eligible=False, customer_id=None)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("cod_enabled", resp.data)
        self.assertFalse(resp.data["cod_eligible"])
