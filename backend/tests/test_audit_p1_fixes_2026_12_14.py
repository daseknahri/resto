"""Regression tests — fresh-eyes audit P1 fixes A1+A2 (+P2 B3/B4), 14 Dec 2026.

A1: guest-COD (no linked customer) delivery/pickup orders are private.
    Anonymous order-status gets the minimal payload; the signed tracking
    token minted at placement unlocks the full body; by-phone lookup no
    longer enumerates order numbers/totals (phone+order-number verified
    recovery re-mints a token).
A2: profile/settings WRITE is owner-only; staff keep read; image/translate
    need perm_edit_menu.
B3: anonymous bare table_label orders are refused (QR slug required);
    staff-created bare-label table orders still work.
B4: promo-code check locks out after repeated invalid guesses.

Unit-level (SimpleTestCase + mocks), mirroring the neighbouring suites.
"""
from datetime import datetime, timezone as dt_tz
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.response import Response as DRFResponse
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from accounts.views import _guest_tracking_token_ok, make_guest_tracking_token
from menu.views import (
    CustomerOrderStatusView,
    CustomerOrdersByPhoneView,
    PlaceOrderView,
    PromoCodeCheckView,
)
from tenancy.api import ImageUploadView, ProfileView, TranslateView

TENANT_ID = 7
ORDER_NUMBER = "ORD-ABC123DEF456"


def _tenant(tenant_id=TENANT_ID):
    return SimpleNamespace(
        id=tenant_id, pk=tenant_id, slug="test", name="Test",
        schema_name="test",
        plan=SimpleNamespace(can_checkout=True, can_whatsapp_order=True),
    )


def _guest_order(fulfillment_type="delivery"):
    item = MagicMock()
    item.dish_slug = "couscous"
    item.dish_name = "Couscous poulet"
    item.qty = 1
    item.unit_price = Decimal("58.00")
    item.subtotal = Decimal("58.00")
    item.options = []
    item.note = ""
    item.is_voided = False
    item.is_comped = False
    item.combo_components = []

    order = MagicMock()
    order.order_number = ORDER_NUMBER
    order.status = "confirmed"
    order.confirmation_state = "confirmed"
    order.is_guest_cod = fulfillment_type == "delivery"
    order.fulfillment_type = fulfillment_type
    order.table_label = "Table 5" if fulfillment_type == "table" else ""
    order.customer_id = None  # guest: no linked customer (the A1 hole)
    order.customer_name = "Guest Secretname"
    order.delivery_address = "Secret Street 1, Iberia, Tanger"
    order.total = Decimal("68.00")
    order.delivery_fee = Decimal("10.00")
    order.tip_amount = Decimal("0.00")
    order.promotion_discount = Decimal("0.00")
    order.loyalty_discount = Decimal("0.00")
    order.wallet_amount_paid = Decimal("0.00")
    order.currency = "MAD"
    order.payment_status = "unpaid"
    order.requires_prepayment = True
    order.owner_note = ""
    order.estimated_ready_minutes = 25
    order.estimated_ready_at = None
    order.scheduled_for = None
    order.delivery_code = "4321"
    order.points_earned = 0
    order.rating = None
    order.items.all.return_value = [item]
    order.created_at = MagicMock()
    order.created_at.isoformat.return_value = "2026-12-14T15:00:00+00:00"
    order.status_updated_at = None
    return order


def _order_chain(objects_mock, order):
    (objects_mock.filter.return_value.prefetch_related.return_value
     .select_related.return_value.defer.return_value.first.return_value) = order


class GuestOrderStatusPrivacyTests(SimpleTestCase):
    """A1: anonymous != full body for guest delivery/pickup; token == full."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrderStatusView.as_view()

    def _get(self, order, token=None):
        params = {"t": token} if token else {}
        req = self.factory.get(f"/api/order-status/{ORDER_NUMBER}/", params)
        req.tenant = _tenant()
        with patch("menu.views.Order.objects") as objects_mock:
            _order_chain(objects_mock, order)
            return self.view(req, order_number=ORDER_NUMBER)

    def test_anonymous_guest_delivery_is_minimal(self):
        resp = self._get(_guest_order("delivery"))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "confirmed")
        self.assertFalse(resp.data["realtime_allowed"])
        for leaked in ("customer_name", "delivery_address", "total", "items",
                       "items_count", "delivery_fee", "promotion_discount",
                       "amount_due", "delivery_code", "delivery",
                       "payment_status", "rating"):
            self.assertNotIn(leaked, resp.data, f"leaked {leaked}")

    def test_anonymous_guest_pickup_is_minimal(self):
        resp = self._get(_guest_order("pickup"))
        self.assertNotIn("customer_name", resp.data)
        self.assertNotIn("items", resp.data)
        self.assertNotIn("total", resp.data)

    def test_tracking_token_unlocks_full_guest_body(self):
        token = make_guest_tracking_token(TENANT_ID, ORDER_NUMBER)
        resp = self._get(_guest_order("delivery"), token=token)
        self.assertEqual(resp.data["customer_name"], "Guest Secretname")
        self.assertEqual(resp.data["delivery_address"],
                         "Secret Street 1, Iberia, Tanger")
        self.assertEqual(resp.data["total"], "68.00")
        self.assertEqual(len(resp.data["items"]), 1)
        # The guest recipient reads the delivery code to the driver.
        self.assertEqual(resp.data["delivery_code"], "4321")
        self.assertTrue(resp.data["realtime_allowed"])

    def test_wrong_order_token_stays_minimal(self):
        token = make_guest_tracking_token(TENANT_ID, "ORD-OTHER000000")
        resp = self._get(_guest_order("delivery"), token=token)
        self.assertNotIn("customer_name", resp.data)
        self.assertNotIn("items", resp.data)

    def test_wrong_tenant_token_stays_minimal(self):
        token = make_guest_tracking_token(999, ORDER_NUMBER)
        resp = self._get(_guest_order("delivery"), token=token)
        self.assertNotIn("customer_name", resp.data)

    def test_garbage_token_stays_minimal(self):
        resp = self._get(_guest_order("delivery"), token="not-a-token")
        self.assertNotIn("customer_name", resp.data)

    def test_anonymous_table_bill_without_name_or_address(self):
        # 21 Dec 2026 P1-next B: order number alone is NOT a table
        # credential -- anonymous table status is minimal like every
        # other lane (placer holds tracking token; participant token
        # gets the redacted own-round payload).
        resp = self._get(_guest_order("table"))
        self.assertEqual(resp.data["status"], "confirmed")
        self.assertFalse(resp.data["realtime_allowed"])
        for leaked in ("customer_name", "delivery_address", "total",
                       "items", "rating", "owner_note"):
            self.assertNotIn(leaked, resp.data, f"leaked {leaked}")


class ByPhoneLookupPrivacyTests(SimpleTestCase):
    """A1: phone alone enumerates nothing; phone+order-number recovers."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = CustomerOrdersByPhoneView.as_view()

    def _order(self):
        order = SimpleNamespace(
            order_number=ORDER_NUMBER, status="confirmed",
            payment_status="unpaid", fulfillment_type="delivery",
            total=Decimal("68.00"), currency="MAD",
            created_at=datetime(2026, 12, 14, tzinfo=dt_tz.utc),
            status_updated_at=None,
        )
        order.items = MagicMock()
        order.items.all.return_value = []
        return order

    def _get(self, params):
        req = self.factory.get("/api/orders/by-phone/", params)
        req.tenant = _tenant()
        with patch("accounts.cache_fail_closed.cache_incr_fixed_window",
                   return_value=1), \
                patch("menu.views.Order") as order_cls:
            chain = (order_cls.objects.filter.return_value
                     .prefetch_related.return_value.order_by.return_value)
            chain.__getitem__.return_value = [self._order()]
            resp = self.view(req)
            filter_kwargs = order_cls.objects.filter.call_args[1]
        return resp, filter_kwargs

    def test_phone_only_strips_order_number_and_total(self):
        resp, kwargs = self._get({"phone": "0612345678"})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertNotIn("order_number", kwargs)
        row = resp.data["results"][0]
        self.assertEqual(row["status"], "confirmed")
        for leaked in ("order_number", "total", "currency",
                       "payment_status", "tracking_token"):
            self.assertNotIn(leaked, row, f"leaked {leaked}")

    def test_phone_plus_order_number_recovers_with_token(self):
        resp, kwargs = self._get(
            {"phone": "0612345678", "order_number": ORDER_NUMBER.lower()})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(kwargs.get("order_number"), ORDER_NUMBER)
        self.assertEqual(kwargs.get("customer_phone_digits"), "612345678")
        row = resp.data["results"][0]
        self.assertEqual(row["order_number"], ORDER_NUMBER)
        self.assertEqual(row["total"], "68.00")
        self.assertTrue(_guest_tracking_token_ok(
            row["tracking_token"], TENANT_ID, ORDER_NUMBER))


def _staff_user(role=User.Roles.TENANT_STAFF, tenant_id=TENANT_ID, **perms):
    user = SimpleNamespace(
        is_authenticated=True, is_active=True, is_superuser=False, is_platform_admin=False,
        role=role, tenant_id=tenant_id, id=11, pk=11,
        perm_manage_orders=True, perm_view_revenue=False,
        perm_edit_menu=False, perm_void=False, perm_kitchen=False,
        effective_perm_manage_orders=lambda: True,
    )
    for key, value in perms.items():
        setattr(user, key, value)
    return user


class ProfileWriteGateTests(SimpleTestCase):
    """A2: waiter/kitchen/driver PATCH -> 403; owner -> 200; staff read ok."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = ProfileView.as_view()

    def _patch(self, user):
        req = self.factory.patch(
            "/api/profile/", {"daily_revenue_goal": "999999.00"}, format="json")
        req.user = user
        req.tenant = _tenant()
        with patch("rest_framework.mixins.UpdateModelMixin.update",
                   return_value=DRFResponse({"ok": True}, status=200)):
            return self.view(req)

    def test_waiter_patch_forbidden(self):
        resp = self._patch(_staff_user())  # manage_orders, no edit_menu
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(resp.data["code"], "owner_only")

    def test_kitchen_patch_forbidden(self):
        resp = self._patch(_staff_user(perm_kitchen=True,
                                       perm_manage_orders=False))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_edit_menu_staff_still_cannot_write_settings(self):
        resp = self._patch(_staff_user(perm_edit_menu=True))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_driver_customer_principal_forbidden(self):
        # A driver/customer principal carries no staff role attrs at all.
        driver = SimpleNamespace(is_authenticated=True, is_active=True, id=99, pk=99)
        resp = self._patch(driver)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_other_tenant_owner_forbidden(self):
        resp = self._patch(_staff_user(role=User.Roles.TENANT_OWNER,
                                       tenant_id=999))
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_owner_patch_allowed(self):
        resp = self._patch(_staff_user(role=User.Roles.TENANT_OWNER))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_staff_read_allowed_other_tenant_read_forbidden(self):
        for user, expected in ((_staff_user(), 200),
                               (_staff_user(tenant_id=999), 403),
                               (SimpleNamespace(is_authenticated=True, is_active=True, id=99, pk=99), 403)):
            req = self.factory.get("/api/profile/")
            req.user = user
            req.tenant = _tenant()
            with patch("rest_framework.mixins.RetrieveModelMixin.retrieve",
                       return_value=DRFResponse({"ok": True}, status=200)):
                resp = self.view(req)
            self.assertEqual(resp.status_code, expected)

    def test_image_and_translate_need_edit_menu(self):
        for view in (ImageUploadView.as_view(), TranslateView.as_view()):
            req = self.factory.post("/api/x/", {}, format="json")
            req.user = _staff_user()  # waiter, edit_menu=False
            req.tenant = _tenant()
            self.assertEqual(view(req).status_code,
                             status.HTTP_403_FORBIDDEN)
            req = self.factory.post("/api/x/", {}, format="json")
            req.user = _staff_user(perm_edit_menu=True)
            req.tenant = _tenant()
            # Passes the gate: fails later on missing file / unconfigured
            # translation service, never 403.
            self.assertNotEqual(view(req).status_code,
                                status.HTTP_403_FORBIDDEN)


class BareTableOrderGateTests(SimpleTestCase):
    """B3: anonymous bare table_label refused; staff bare label allowed."""

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PlaceOrderView.as_view()
        closure = patch("menu.views.is_closure_date", return_value=False)
        closure.start()
        self.addCleanup(closure.stop)
        # Table ordering is full_pos-only (21 Dec P0 gate); these mocked
        # tenants carry no plan code, which now fails closed to
        # menu_whatsapp -- pin the product this suite exercises.
        _tpc = patch("tenancy.menu_only.tenant_product_code",
                     return_value="full_pos")
        _tpc.start()
        self.addCleanup(_tpc.stop)
        # P0-5 (21 Dec): staff bare-label lane needs perm_manage_orders
        # + clocked-in; this waiter is on shift.
        _clock = patch("menu.views._staff_clocked_in", return_value=True)
        _clock.start()
        self.addCleanup(_clock.stop)

    def _profile(self):
        return SimpleNamespace(
            is_menu_published=True, is_menu_temporarily_disabled=False,
            is_open=True, delivery_fee="0",
            capabilities={"dine_in": True, "tables": True},
        )

    def _dish(self):
        dish = MagicMock()
        dish.slug = "burger"
        dish.name = "Burger"
        dish.price = Decimal("10.00")
        dish.currency = "MAD"
        dish.stock_qty = None
        dish.combo_components.all.return_value = []
        dish.category = None
        return dish

    def _post(self, principal=None):
        payload = {
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "table",
            "table_label": "Table 99",
        }
        req = self.factory.post("/api/place-order/", payload, format="json")
        req.tenant = _tenant()
        req.session = {}
        if principal is not None:
            force_authenticate(req, user=principal)
        with patch("menu.views.Profile.objects") as profile_mock, \
                patch("menu.views.Dish.objects") as dish_mock, \
                patch("menu.views.DishOption.objects") as opt_mock, \
                patch("menu.views.Promotion.objects") as promo_mock, \
                patch("menu.views.Order.objects") as order_mock, \
                patch("menu.views.OrderItem.objects"), \
                patch("menu.views._generate_order_number",
                      return_value=ORDER_NUMBER), \
                patch("menu.views.transaction") as tx_mock:
            profile_mock.filter.return_value.first.return_value = self._profile()
            (dish_mock.filter.return_value.select_related.return_value
             .prefetch_related.return_value) = [self._dish()]
            opt_mock.filter.return_value = []
            promo_mock.filter.return_value = []
            mock_order = MagicMock()
            mock_order.order_number = ORDER_NUMBER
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
            mock_order.customer_name = ""
            order_mock.create.return_value = mock_order
            order_mock.filter.return_value.first.return_value = None
            cm = MagicMock()
            cm.__enter__ = MagicMock(return_value=None)
            cm.__exit__ = MagicMock(return_value=False)
            tx_mock.atomic.return_value = cm
            return self.view(req)

    def test_anonymous_bare_table_label_refused(self):
        resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "table_slug_required")

    def test_staff_bare_table_label_not_refused_by_slug_gate(self):
        waiter = _staff_user()
        waiter.is_staff = False
        resp = self._post(principal=waiter)
        # Whatever happens downstream (mocked creation), the slug gate must
        # not be what stops a waiter-created custom-label table order.
        self.assertNotEqual(
            getattr(resp, "data", {}).get("code"), "table_slug_required")


class PromoOracleThrottleTests(SimpleTestCase):
    """B4: repeated invalid promo guesses lock out with 429."""

    IP = "203.0.113.77"
    KEY = f"promo_check_fail:{TENANT_ID}:{IP}"

    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = PromoCodeCheckView.as_view()
        cache.delete(self.KEY)
        self.addCleanup(cache.delete, self.KEY)

    def _get(self, code, promo=None):
        req = self.factory.get("/api/promo-code-check/", {"code": code})
        req.META["REMOTE_ADDR"] = self.IP
        req.user = MagicMock(is_authenticated=False)
        req.tenant = _tenant()
        with patch("menu.views.Promotion.objects") as promo_mock, \
                patch("menu.views._is_promo_active_now", return_value=True):
            (promo_mock.filter.return_value.order_by.return_value
             .first.return_value) = promo
            return self.view(req)

    def test_invalid_guesses_lock_out(self):
        for _ in range(PromoCodeCheckView._MAX_INVALID):
            resp = self._get("GUESS")
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            self.assertFalse(resp.data["valid"])
        resp = self._get("GUESS")
        self.assertEqual(resp.status_code,
                         status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(resp.data["code"], "promo_rate_limited")

    def test_valid_code_clears_failure_counter(self):
        for _ in range(3):
            self._get("GUESS")
        promo = SimpleNamespace(
            name="Happy", description="", promo_type="percentage",
            discount_value=Decimal("10.00"),
            min_order_amount=Decimal("0.00"),
            max_uses=None, use_count=0,
        )
        resp = self._get("HAPPY", promo=promo)
        self.assertTrue(resp.data["valid"])
        self.assertIsNone(cache.get(self.KEY))
