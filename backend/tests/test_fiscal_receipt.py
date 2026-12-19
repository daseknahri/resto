"""Moroccan fiscal receipt (16 Dec 2026): per-rate TVA, snapshot, numbering.

Mock-based SimpleTestCase (no DB), matching the suite convention. The
counter/issue path is tested with mocked model managers; true row-locking
is Postgres select_for_update semantics.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from menu.fiscal import build_snapshot, issue_receipt
from menu.tax import tva_breakdown_by_rate
from tenancy.menu_only import menu_only_blocked
from tenancy.serializers import ProfileSerializer


class TvaBreakdownByRateTests(SimpleTestCase):
    def test_groups_by_rate_and_reconciles(self):
        # 110 @10% (HT 100, TVA 10) + 120 @20% (HT 100, TVA 20)
        out = tva_breakdown_by_rate([(110, 10), (120, 20)])
        self.assertEqual([b["rate"] for b in out], ["10.00", "20.00"])
        self.assertEqual(out[0]["net_ht"], "100.00")
        self.assertEqual(out[0]["tva_amount"], "10.00")
        self.assertEqual(out[1]["net_ht"], "100.00")
        self.assertEqual(out[1]["tva_amount"], "20.00")
        for b in out:
            self.assertEqual(
                Decimal(b["net_ht"]) + Decimal(b["tva_amount"]),
                Decimal(b["gross_ttc"]),
            )

    def test_same_rate_merges_and_zero_bucket_kept(self):
        out = tva_breakdown_by_rate([(55, 10), (55, 10), (30, 0)])
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["gross_ttc"], "30.00")
        self.assertEqual(out[0]["tva_amount"], "0.00")
        self.assertEqual(out[1]["gross_ttc"], "110.00")

    def test_empty_and_zero_lines(self):
        self.assertEqual(tva_breakdown_by_rate([]), [])
        self.assertEqual(tva_breakdown_by_rate([(0, 0)]), [])


def _item(name, subtotal, rate, qty=1, comped=False, voided=False):
    return SimpleNamespace(
        dish_slug=name.lower().replace(" ", "-"), dish_name=name,
        unit_price=Decimal(str(subtotal)), qty=qty,
        subtotal=Decimal(str(subtotal)), tva_rate=rate,
        is_comped=comped, is_voided=voided,
    )


def _order(items, total, delivery=0, tip=0, promo=0, loyalty=0):
    return SimpleNamespace(
        items=SimpleNamespace(all=lambda: items),
        payments=SimpleNamespace(all=lambda: [
            SimpleNamespace(method="cash", amount=Decimal(str(total)))
        ]),
        total=Decimal(str(total)), delivery_fee=Decimal(str(delivery)),
        tip_amount=Decimal(str(tip)), promotion_discount=Decimal(str(promo)),
        loyalty_discount=Decimal(str(loyalty)),
        order_number="ORD-1", fulfillment_type="table", table_label="T3",
        customer_name="Sara", currency="MAD", payment_status="paid",
        status="completed",
    )


def _profile(**kw):
    base = dict(
        legal_name="Cafe Atlas SARL", address="1 Rue de Tanger", phone="0612",
        ice="123456789012345", rc_number="RC-77", if_number="IF-88",
        patente_number="PAT-99", vat_rate=Decimal("10"), vat_label="TVA",
        receipt_message="Merci",
    )
    base.update(kw)
    return SimpleNamespace(**base)


class BuildSnapshotTests(SimpleTestCase):
    def test_identity_and_per_category_rates(self):
        order = _order(
            [_item("Tajine", 110, Decimal("10")), _item("Vin", 120, Decimal("20"))],
            total=230,
        )
        with patch("menu.fiscal.Dish") as dish_model:
            dish_model.objects.filter.return_value.select_related.return_value = []
            snap = build_snapshot(order, _profile(), tenant_name="Atlas")
        self.assertEqual(snap["legal_name"], "Cafe Atlas SARL")
        self.assertEqual(snap["ice"], "123456789012345")
        self.assertEqual(snap["rc_number"], "RC-77")
        self.assertEqual(snap["total_ht"], "200.00")
        self.assertEqual(snap["total_tva"], "30.00")
        self.assertEqual(snap["total_ttc"], "230.00")
        self.assertEqual(len(snap["tva_breakdown"]), 2)

    def test_discount_allocated_and_delivery_excluded(self):
        # Food 200, promo -20, delivery 15 → paid 195; TVA base = 180 @10%.
        order = _order([_item("Menu", 200, Decimal("10"))], total=195,
                       delivery=15, promo=20)
        snap = build_snapshot(order, _profile(), tenant_name="Atlas")
        self.assertEqual(snap["lines"][0]["paid_ttc"], "180.00")
        self.assertEqual(snap["tva_breakdown"][0]["gross_ttc"], "180.00")
        self.assertEqual(snap["discount"], "20.00")
        self.assertEqual(snap["delivery_fee"], "15.00")

    def test_voided_excluded_comped_zero(self):
        order = _order(
            [_item("A", 110, Decimal("10")),
             _item("B", 50, Decimal("10"), voided=True),
             _item("C", 40, Decimal("10"), comped=True)],
            total=110,
        )
        snap = build_snapshot(order, _profile(), tenant_name="Atlas")
        self.assertEqual([l["name"] for l in snap["lines"]], ["A", "C"])
        self.assertEqual(snap["total_ttc"], "110.00")

    def test_null_rate_falls_back_to_profile_default(self):
        order = _order([_item("Soupe", 55, None)], total=55)
        with patch("menu.fiscal.Dish") as dish_model:
            dish_model.objects.filter.return_value.select_related.return_value = []
            snap = build_snapshot(order, _profile(), tenant_name="Atlas")
        self.assertEqual(snap["lines"][0]["tva_rate"], "10.00")
        self.assertEqual(snap["total_tva"], "5.00")


class IssueReceiptTests(SimpleTestCase):
    def _run_issue(self, existing=None, counter_number=41):
        order = _order([_item("Tajine", 110, Decimal("10"))], total=110)
        order.id = 7
        counter = SimpleNamespace(last_number=counter_number, save=MagicMock())
        created = SimpleNamespace(
            id=1, year=2026, number=counter_number + 1,
            display_number=f"2026-{counter_number + 1:06d}",
            snapshot={}, issued_at=None,
        )
        with patch("menu.fiscal.FiscalReceipt") as receipt_model, \
             patch("menu.fiscal.FiscalCounter") as counter_model, \
             patch("menu.fiscal.transaction"):
            receipt_model.objects.filter.return_value.first.return_value = existing
            receipt_model.objects.select_for_update.return_value.filter.return_value.first.return_value = existing
            receipt_model.objects.create.return_value = created
            counter_model.objects.select_for_update.return_value.get_or_create.return_value = (counter, False)
            receipt, was_created = issue_receipt(order, _profile(), tenant_name="Atlas", user_id=3)
        return receipt, was_created, counter, receipt_model

    def test_allocates_next_sequential_number(self):
        receipt, created, counter, receipt_model = self._run_issue()
        self.assertTrue(created)
        self.assertEqual(counter.last_number, 42)
        kwargs = receipt_model.objects.create.call_args.kwargs
        self.assertEqual(kwargs["number"], 42)
        self.assertEqual(kwargs["issued_by_user_id"], 3)
        self.assertEqual(kwargs["snapshot"]["ice"], "123456789012345")

    def test_reissue_returns_existing_same_number(self):
        existing = SimpleNamespace(id=9, year=2026, number=5,
                                   display_number="2026-000005",
                                   snapshot={}, issued_at=None)
        receipt, created, counter, receipt_model = self._run_issue(existing=existing)
        self.assertFalse(created)
        self.assertEqual(receipt.number, 5)
        receipt_model.objects.create.assert_not_called()


class FiscalIdentityValidationTests(SimpleTestCase):
    def test_ice_must_be_15_digits_or_blank(self):
        s = ProfileSerializer()
        self.assertEqual(s.validate_ice("123456789012345"), "123456789012345")
        self.assertEqual(s.validate_ice(" 12345 6789012345 "), "123456789012345")
        self.assertEqual(s.validate_ice(""), "")
        for bad in ["123", "12345678901234a", "1234567890123456"]:
            with self.assertRaises(Exception):
                s.validate_ice(bad)


class MenuOnlyFiscalSurfaceTests(SimpleTestCase):
    def test_photo_import_allowed_fiscal_blocked_in_menu_only(self):
        # Superseded 19 Dec (never-stop audit c292): fiscal receipt is
        # an in-system-order surface -- blocked for P1 menu+WhatsApp,
        # kept for P2 online ordering. Photo-import is menu builder
        # and stays open in menu-only mode.
        from tenancy.menu_only import product_blocked

        for path, method in [
            ("/api/owner/menu/photo-import/extract/", "POST"),
            ("/api/owner/menu/photo-import/confirm/", "POST"),
        ]:
            self.assertFalse(menu_only_blocked(path, method), path)
        for path, method in [
            ("/api/owner/orders/9/fiscal-receipt/", "POST"),
            ("/api/owner/orders/9/fiscal-receipt/", "GET"),
            ("/api/owner/orders/9/fiscal-receipt.pdf", "GET"),
        ]:
            self.assertTrue(menu_only_blocked(path, method), path)
            self.assertFalse(
                product_blocked(path, "online_ordering", method), path)


class FiscalReceiptViewAuthTests(SimpleTestCase):
    def test_outsider_403(self):
        from accounts.models import User
        from menu.views import OwnerFiscalReceiptView

        user = MagicMock(spec=User)
        user.is_authenticated = True
        user.is_superuser = False
        user.is_platform_admin = False
        user.role = User.Roles.TENANT_OWNER
        user.tenant_id = 99
        user.Roles = User.Roles
        req = APIRequestFactory().post("/api/owner/orders/1/fiscal-receipt/")
        req.user = user
        req.tenant = SimpleNamespace(id=1, name="Atlas")
        resp = OwnerFiscalReceiptView.as_view()(req, order_id=1)
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)
