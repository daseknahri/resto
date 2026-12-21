"""Gap round 14 Dec 2026 (b) regression tests.

P1: branch-unavailable at checkout must RAISE through transaction.atomic
    (rollback of stock/promo decrements), never return a Response from
    inside the atomic block (which commits them with no order).
P2: owner staff PATCH validates permissions before mutating the PIN;
    PIN set/switch accept ASCII digits only (pad parity).
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from menu.order_service import BranchUnavailableError
from menu.views import PlaceOrderView

ORDER_NUMBER = "ORD-ABC123DEF456"


def _tenant():
    return SimpleNamespace(
        id=7, pk=7, slug="test", name="Test", schema_name="test",
        plan=SimpleNamespace(can_checkout=True, can_whatsapp_order=True),
    )


def _staff():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_STAFF
    u.tenant_id = 7
    u.id = 20
    u.pk = 20
    u.perm_manage_orders = True
    u.perm_kitchen = False
    return u


class BranchUnavailableRollbackTests(SimpleTestCase):
    def test_branch_unavailable_raises_through_atomic_no_order(self):
        factory = APIRequestFactory()
        payload = {
            "items": [{"slug": "burger", "qty": 1}],
            "fulfillment_type": "table",
            "table_label": "Table 99",
            "branch": "closed-branch",
        }
        req = factory.post("/api/place-order/", payload, format="json")
        req.tenant = _tenant()
        req.session = {}
        force_authenticate(req, user=_staff())
        profile = SimpleNamespace(
            is_menu_published=True, is_menu_temporarily_disabled=False,
            is_open=True, delivery_fee="0",
            capabilities={"dine_in": True, "tables": True},
        )
        dish = MagicMock()
        dish.slug = "burger"
        dish.name = "Burger"
        dish.price = Decimal("10.00")
        dish.currency = "MAD"
        dish.stock_qty = None
        dish.combo_components.all.return_value = []
        dish.category = None
        with patch("tenancy.menu_only.tenant_product_code",
                   return_value="full_pos"), \
                patch("menu.views.is_closure_date", return_value=False), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views.Profile.objects") as profile_mock, \
                patch("menu.views.Dish.objects") as dish_mock, \
                patch("menu.views.DishOption.objects") as opt_mock, \
                patch("menu.views.Promotion.objects") as promo_mock, \
                patch("menu.views.Order.objects") as order_mock, \
                patch("menu.views.OrderItem.objects"), \
                patch("menu.views._generate_order_number",
                      return_value=ORDER_NUMBER), \
                patch("menu.order_service.resolve_order_branch",
                      side_effect=BranchUnavailableError("closed-branch")), \
                patch("menu.views.transaction") as tx_mock:
            profile_mock.filter.return_value.first.return_value = profile
            (dish_mock.filter.return_value.select_related.return_value
             .prefetch_related.return_value) = [dish]
            opt_mock.filter.return_value = []
            promo_mock.filter.return_value = []
            order_mock.filter.return_value.first.return_value = None
            cm = MagicMock()
            cm.__enter__ = MagicMock(return_value=None)
            cm.__exit__ = MagicMock(return_value=False)
            tx_mock.atomic.return_value = cm
            resp = PlaceOrderView.as_view()(req)
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(resp.data["code"], "branch_unavailable")
            order_mock.create.assert_not_called()
            # The atomic block must exit WITH an exception (rollback),
            # not cleanly (commit of stock/promo decrements).
            exc_type = cm.__exit__.call_args.args[0]
            self.assertIsNotNone(exc_type)


class PinPatchValidationOrderTests(SimpleTestCase):
    """Invalid permissions payload must not rotate the PIN."""

    def _patch(self, body):
        from accounts.views import OwnerStaffDeleteView
        owner = _staff()
        owner.role = User.Roles.TENANT_OWNER
        req = APIRequestFactory().patch(
            "/api/owner/staff/21/", body, format="json")
        req.user = owner
        req.tenant = _tenant()
        staff_user = MagicMock()
        staff_user.staff_pin_hash = "old-hash"
        with patch("accounts.models.User.objects") as mock_users:
            mock_users.filter.return_value.first.return_value = staff_user
            resp = OwnerStaffDeleteView.as_view()(req, staff_id=21)
        return resp, staff_user

    def test_invalid_permissions_leaves_pin_untouched(self):
        resp, staff_user = self._patch(
            {"pin": "2580", "permissions": "not-a-dict"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(staff_user.staff_pin_hash, "old-hash")
        staff_user.save.assert_not_called()

    def test_unicode_digit_pin_refused(self):
        # Arabic-Indic digits: isdigit() is True but the pad cannot enter
        # them, so accepting would set an unusable PIN.
        resp, staff_user = self._patch({"pin": "٢٥٨٠"})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "pin_invalid")
        self.assertEqual(staff_user.staff_pin_hash, "old-hash")
