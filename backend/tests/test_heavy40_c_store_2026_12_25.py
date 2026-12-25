"""Heavy40 C store: customer shop vocab payload + selected-variant
medicine guard (25 Dec 2026).

Proven gaps on heavy39-integrate 0019f95a:
- Customer OrderStatus / FindMyOrder / MarketplaceOrderStatus
  payloads carried no business_type, so a shop customer read
  "Preparing" (kitchen wording) while the owner side already
  reads "Packing" (heavy38/39 C).
- A medicine named only as the SELECTED variant/option under a
  generic product ("Boite 30", variant "Doliprane 1000") passed
  every transaction path: the guard only judged the dish.
- Order-status email said "being prepared" / "the restaurant
  was too busy" for shop tenants too.
"""
import pathlib
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory


def _dish(name="Boite 30", **kw):
    base = dict(
        name=name, slug="boite-30", selling_mode="piece",
        price_visibility="public", attributes={}, name_i18n={},
        category=SimpleNamespace(name="Hygiene & Care", name_i18n={}),
        option_groups=[],
    )
    base.update(kw)
    return SimpleNamespace(**base)


def _opt(name="Doliprane 1000", dish=None, **kw):
    base = dict(
        id=7, name=name, name_i18n={}, brand="",
        price_delta=Decimal("0"), price_absolute=None,
        dish=dish, sku="", barcode="", stock_qty=None,
        is_available=True,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class SelectedVariantMedicineTests(SimpleTestCase):
    def test_selected_option_medicine_blocked(self):
        from menu.pharmacy_guard import selected_options_block_reason
        dish = _dish()
        for opt in (
                _opt(dish=dish),
                _opt(name="Paracetamol500mg", dish=dish),
                _opt(name="Format 30", brand="Augmentin", dish=dish),
                _opt(name="Format 30",
                     name_i18n={"ar": "باراسيتامول"}, dish=dish),
                {"name": "Doliprane", "brand": ""},
        ):
            self.assertEqual(
                selected_options_block_reason([opt]),
                "medicine_not_sold_online", repr(opt))

    def test_selected_option_parapharmacy_passes(self):
        from menu.pharmacy_guard import selected_options_block_reason
        dish = _dish(name="Creme hydratante")
        for opt in (
                _opt(name="Tube 200ml", dish=dish),
                _opt(name="Vitamin C 1000mg", dish=dish),
                _opt(name="Rouge", brand="La Roche", dish=dish),
        ):
            self.assertIsNone(
                selected_options_block_reason([opt]), repr(opt))
        self.assertIsNone(selected_options_block_reason([]))
        self.assertIsNone(selected_options_block_reason(None))

    def test_price_line_options_refuses_medicine_variant(self):
        from menu.order_service import price_line_options
        dish = _dish()
        opt = _opt(dish=dish)
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            _price, _snaps, err = price_line_options(
                dish, [7], {7: opt}, Decimal("40"))
        self.assertIsNotNone(err)
        self.assertEqual(err["code"], "medicine_not_sold_online")
        self.assertEqual(err["dish_slug"], "boite-30")

    def test_price_line_options_parapharmacy_variant_passes(self):
        from menu.order_service import price_line_options
        dish = _dish(name="Creme hydratante")
        opt = _opt(name="Tube 200ml", dish=dish)
        with patch("menu.views._validate_option_group_selections",
                   return_value=None):
            price, snaps, err = price_line_options(
                dish, [7], {7: opt}, Decimal("40"))
        self.assertIsNone(err)
        self.assertEqual(price, Decimal("40"))
        self.assertEqual(snaps[0]["name"], "Tube 200ml")

    def test_reorder_never_seeds_medicine_variant(self):
        from menu.shop_pricing import reorder_resolved_price
        dish = _dish()
        self.assertIsNone(reorder_resolved_price(
            dish, [_opt(dish=dish)], Decimal("40")))
        self.assertEqual(
            reorder_resolved_price(
                _dish(name="Creme hydratante"),
                [_opt(name="Tube 200ml")], Decimal("40")),
            Decimal("40.00"))


class BusinessTypePayloadTests(SimpleTestCase):
    def _order(self):
        item = MagicMock()
        item.qty = 1
        item.is_voided = False
        item.is_comped = False
        item.unit_price = Decimal("40.00")
        item.subtotal = Decimal("40.00")
        item.options = []
        order = MagicMock()
        order.order_number = "ORD123"
        order.status = "preparing"
        order.fulfillment_type = "pickup"
        order.customer_id = None
        order.rating = None
        order.total = Decimal("40.00")
        order.delivery_fee = Decimal("0")
        order.tip_amount = Decimal("0")
        order.promotion_discount = Decimal("0")
        order.loyalty_discount = Decimal("0")
        order.wallet_amount_paid = Decimal("0")
        order.currency = "MAD"
        order.items.all.return_value = [item]
        order.created_at.isoformat.return_value = "2026-12-25T10:00:00+00:00"
        order.status_updated_at = None
        order.estimated_ready_at = None
        order.scheduled_for = None
        order.delivery_code = ""
        order.delivery_proof_photo_url = ""
        order.confirmation_state = "none"
        order.is_guest_cod = False
        order.confirm_state = "none"
        order.table_slug = ""
        order.session_id = None
        return order

    def test_order_status_payload_carries_business_type(self):
        from menu.views import CustomerOrderStatusView
        factory = APIRequestFactory()
        req = factory.get("/api/order-status/ORD123/")
        req.tenant = SimpleNamespace(
            id=3,
            profile=SimpleNamespace(
                business_type="retail", receipt_message="",
                phone="0600000000", vat_rate=0, vat_label=""))
        order = self._order()
        with patch("menu.views.Order.objects") as objects_mock:
            chain = (objects_mock.filter.return_value
                     .prefetch_related.return_value
                     .select_related.return_value
                     .defer.return_value)
            chain.first.return_value = order
            resp = CustomerOrderStatusView.as_view()(
                req, order_number="ORD123")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data.get("business_type"), "retail")

    def test_by_phone_rows_carry_business_type(self):
        from menu.views import CustomerOrdersByPhoneView
        factory = APIRequestFactory()
        req = factory.get("/api/orders/by-phone/?phone=0612345678")
        req.tenant = SimpleNamespace(
            id=3, profile=SimpleNamespace(business_type="pharmacy"))
        order = self._order()
        order.items.all.return_value = []
        with patch.object(
                CustomerOrdersByPhoneView, "_is_rate_limited",
                return_value=False), \
                patch("menu.views.Order.objects") as objects_mock:
            chain = (objects_mock.filter.return_value
                     .prefetch_related.return_value
                     .order_by.return_value)
            chain.__getitem__.return_value = [order]
            resp = CustomerOrdersByPhoneView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.data["results"][0].get("business_type"), "pharmacy")

    def test_marketplace_status_payloads_carry_business_type(self):
        # Both the non-owner minimal and owner bodies (source pin:
        # the view needs a tenant schema to run end to end).
        src = pathlib.Path(
            "accounts/views.py").read_text(encoding="utf-8")
        start = src.index("class MarketplaceOrderStatusView")
        end = src.index("class MarketplaceOrderCancelView")
        body = src[start:end]
        self.assertGreaterEqual(body.count('"business_type"'), 2)
        # Guest tracking payload (OrderStatus guest-link fallback).
        start = src.index("class OrderTrackingView")
        end = src.index("class DeliveryRatingView")
        self.assertIn('"business_type"', src[start:end])


class EmailVocabTests(SimpleTestCase):
    def test_shop_email_says_being_packed(self):
        from menu import views as menu_views
        order = MagicMock()
        order.customer.email = "c@example.test"
        order.customer.notify_order_updates = True
        order.order_number = "ORD123"
        order.customer_name = "Sara"
        order.estimated_ready_minutes = None
        order.owner_note = ""
        order.cancel_reason = ""
        tenant = SimpleNamespace(
            name="Magic Stic",
            profile=SimpleNamespace(business_type="retail"))
        with patch("menu.views.send_mail") as send_mail, \
                patch("accounts.notifications.record_notification"):
            menu_views._send_order_status_email(
                order, tenant, menu_views.Order.Status.PREPARING)
        message = send_mail.call_args.kwargs["message"]
        self.assertIn("being packed", message)
        self.assertNotIn("being prepared", message)
