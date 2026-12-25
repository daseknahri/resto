"""Heavy42 C store (25 Dec 2026): medicine leetspeak/phrase evasion,
dispatch-time medicine re-check (heavy41 residuals).

Proven gaps on heavy41-integrate 7e674eac:
- Leetspeak spellings ("D0liprane", "P4r4cetamol") and hyphenated
  phrases ("Anti-inflammatoire", "Sirop-antitussif") passed the
  medicine lexicon (heavy41 residual: leetspeak not folded).
- No dispatch-time re-check (store-B/heavy41 residual): an order
  placed for a parapharmacy product whose catalogue row was then
  renamed/flagged as a medicine (or whose snapshot names one)
  confirmed / went out for delivery / completed with no guard --
  single PATCH and bulk confirm both dispatch drivers at confirm.
"""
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


def _item(name="Creme hydratante", slug="creme", **kw):
    base = dict(
        dish_name=name, dish_slug=slug, options=[],
        combo_components=[], is_voided=False,
    )
    base.update(kw)
    return SimpleNamespace(**base)


class _Atomic:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class MedicineLeetPhraseTests(SimpleTestCase):
    def test_leetspeak_and_hyphenated_phrases_blocked(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in (
                "D0liprane 1000",
                "P4r4cetamol 500",
                "Am0xicilline 500",
                "1buprofene 400",
                "Dolipr@ne 1000",
                "Anti-inflammatoire gel",
                "Sirop-antitussif",
                "Pilule-contraceptive",
                "4nti inflammatoire",
        ):
            self.assertEqual(
                medicine_block_reason(_dish(name=name)),
                "medicine_not_sold_online", name)

    def test_parapharmacy_still_passes(self):
        from menu.pharmacy_guard import medicine_block_reason
        for name in (
                "Vitamin B12",
                "Omega 3",
                "Creme SPF 50",
                "Tube 200ml",
                "Vitamin C 1000mg",
                "Shampoing anti-chute",
                "Sirop anti-toux",
                "T-shirt XL",
                "Pack 12 lingettes",
                "Eau H2O 500ml",
        ):
            self.assertIsNone(
                medicine_block_reason(_dish(name=name)), name)


class DispatchRecheckHelperTests(SimpleTestCase):
    def test_snapshot_and_current_catalogue_judged(self):
        from menu.pharmacy_guard import order_items_block_reason
        # Snapshot names the medicine (legacy/import order line).
        self.assertEqual(
            order_items_block_reason([_item(name="Doliprane 1000")]),
            "medicine_not_sold_online")
        # Selected variant snapshot names it.
        self.assertEqual(
            order_items_block_reason([_item(options=[
                {"name": "Tube 200ml", "brand": "Doliprane"}])]),
            "medicine_not_sold_online")
        # Combo component snapshot names it.
        self.assertEqual(
            order_items_block_reason([_item(combo_components=[
                {"name": "Paracetamol 500", "qty": 1}])]),
            "medicine_not_sold_online")
        # Renamed/flagged after placement: current catalogue row.
        renamed = _dish(name="Doliprane 1000", slug="creme")
        self.assertEqual(
            order_items_block_reason(
                [_item()], dishes_by_slug={"creme": renamed}),
            "medicine_not_sold_online")
        flagged = _dish(
            name="Creme", slug="creme",
            attributes={"regulated_medicine": "true"})
        self.assertEqual(
            order_items_block_reason(
                [_item()], dishes_by_slug={"creme": flagged}),
            "medicine_not_sold_online")

    def test_clean_and_voided_lines_pass(self):
        from menu.pharmacy_guard import order_items_block_reason
        self.assertIsNone(order_items_block_reason([_item()]))
        self.assertIsNone(order_items_block_reason(
            [_item(name="Doliprane 1000", is_voided=True)]))
        self.assertIsNone(order_items_block_reason([]))
        self.assertIsNone(order_items_block_reason(None))


def _owner_req(factory, method, url, data):
    req = getattr(factory, method)(url, data, format="json")
    req.user = SimpleNamespace(id=10, is_authenticated=True,
                               is_active=True, is_staff=False,
                               is_superuser=False)
    req.tenant = SimpleNamespace(id=1, slug="demo", name="Demo",
                                 profile=SimpleNamespace(
                                     business_type="pharmacy"))
    return req


class DispatchRecheckViewTests(SimpleTestCase):
    def _patch_single(self, order, dishes):
        patches = [
            patch("menu.views._can_kitchen", return_value=True),
            patch("menu.views._is_kitchen_only", return_value=False),
            patch("menu.views._staff_clocked_in", return_value=True),
            patch("menu.views._cross_branch_response_for_order_id",
                  return_value=None),
            patch("menu.views._pending_confirm_response",
                  return_value=None),
            patch("menu.views._delivery_job_ready_minutes",
                  return_value=20),
            patch("menu.views.transaction"),
            patch("menu.views.Order.objects"),
            patch("menu.views.Dish.objects"),
        ]
        mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        mocks[6].atomic.return_value = _Atomic()
        chain = mocks[7].select_for_update.return_value
        chain.select_related.return_value.filter.return_value \
            .first.return_value = order
        dchain = mocks[8].filter.return_value
        dchain.select_related.return_value \
            .prefetch_related.return_value = dishes
        return mocks

    def _order(self, status_val, item):
        return SimpleNamespace(
            id=5, order_number="ORD-5", status=status_val,
            fulfillment_type="delivery", owner_note="",
            estimated_ready_minutes=None, estimated_ready_at=None,
            status_updated_at=None, payment_status="paid",
            total="40.00", confirmation_state="none",
            handled_by_user_id=10, customer=None,
            items=SimpleNamespace(all=lambda: [item]),
        )

    def test_out_for_delivery_refused_after_rename(self):
        from menu.views import OwnerOrderStatusUpdateView
        order = self._order("ready", _item())
        renamed = _dish(name="Doliprane 1000", slug="creme")
        self._patch_single(order, [renamed])
        req = _owner_req(APIRequestFactory(), "patch",
                         "/api/owner/orders/5/status/",
                         {"status": "out_for_delivery"})
        resp = OwnerOrderStatusUpdateView.as_view()(req, order_id=5)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "medicine_not_sold_online")
        self.assertEqual(order.status, "ready")

    def test_confirm_refused_and_cancel_still_allowed(self):
        from menu.views import OwnerOrderStatusUpdateView
        order = self._order("pending", _item(name="D0liprane 1000"))
        self._patch_single(order, [])
        req = _owner_req(APIRequestFactory(), "patch",
                         "/api/owner/orders/5/status/",
                         {"status": "confirmed"})
        resp = OwnerOrderStatusUpdateView.as_view()(req, order_id=5)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "medicine_not_sold_online")
        self.assertEqual(order.status, "pending")

    def test_bulk_confirm_skips_medicine_order(self):
        from accounts.models import User
        from menu.views import OwnerOrderBulkStatusView
        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.is_active = True
        user.pk = 10
        user.id = 10
        user.is_superuser = False
        user.is_staff = False
        user.is_platform_admin = False
        user.role = User.Roles.TENANT_OWNER
        user.tenant_id = 1
        user.effective_perm_edit_menu.return_value = True
        user.Roles = User.Roles

        def bulk_order(pk, item):
            return SimpleNamespace(
                id=pk, order_number=f"ORD-{pk}", status="pending",
                handled_by_user_id=None, fulfillment_type="pickup",
                customer=None, confirmation_state="none",
                confirm_state="none", status_updated_at=None,
                items=SimpleNamespace(all=lambda: [item]),
            )

        bad = bulk_order(1, _item(name="Doliprane 1000"))
        good = bulk_order(2, _item())
        factory = APIRequestFactory()
        req = factory.post("/api/owner/orders/bulk-status/",
                           {"order_ids": [1, 2], "status": "confirmed"},
                           format="json")
        req.user = user
        req.tenant = SimpleNamespace(id=1, slug="demo", name="Demo")
        with patch("menu.views.transaction") as tx, \
                patch("menu.views.Order.objects") as om, \
                patch("menu.views.Dish.objects") as dm, \
                patch("menu.order_service.decrement_deferred_stock",
                      return_value=None), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.views._mark_table_occupied"), \
                patch("accounts.tasks.enqueue"), \
                patch("accounts.wallet_service."
                      "capture_marketplace_commission"):
            tx.atomic.return_value = _Atomic()
            om.select_for_update.return_value = om
            om.filter.return_value.select_related.return_value \
                .__getitem__ = MagicMock(return_value=[bad, good])
            dm.filter.return_value.select_related.return_value \
                .prefetch_related.return_value = []
            resp = OwnerOrderBulkStatusView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["updated"], 1)
        self.assertEqual(resp.data["skipped"], 1)
        self.assertEqual(
            resp.data.get("medicine_blocked_order_ids"), [1])
        self.assertEqual(bad.status, "pending")
        self.assertEqual(good.status, "confirmed")
