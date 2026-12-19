"""Never-stop audit/rebuild 19 Dec 2026: wrong-way architecture fixes.

P1/P2 table-session leak, fail-closed product lookup, split-share math
(equal/seat recomputed from shrinking balance), duplicate item split,
shared-wallet journal guards, reservation capacity fail-closed.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase, override_settings

from menu import table_session_service as svc
from tenancy.menu_only import product_blocked, tenant_product_code


class ProductLeakTests(SimpleTestCase):
    def test_table_session_pos_only(self):
        for path in ("/api/table-session/t7/", "/api/table-session/t7/pay-wallet/",
                     "/api/table-session/t7/ask-bill/"):
            self.assertTrue(product_blocked(path, "menu_whatsapp"), path)
            self.assertTrue(product_blocked(path, "online_ordering"), path)
            self.assertFalse(product_blocked(path, "full_pos"), path)

    def test_p1_extra_leaks_closed_p2_keeps_online(self):
        for path in ("/api/owner/ratings/",
                     "/api/happy-hours/", "/api/happy-hours/3/",
                     "/api/owner/orders/9/fiscal-receipt/",
                     "/api/owner/orders/9/fiscal-receipt.pdf",
                     "/api/orders/ABC/rate/", "/api/order-status/ABC/cancel/"):
            self.assertTrue(product_blocked(path, "menu_whatsapp"), path)
        # P2 online ordering keeps dashboard/ratings/happy-hours/fiscal.
        for path in ("/api/owner/dashboard/", "/api/owner/ratings/",
                     "/api/happy-hours/", "/api/owner/orders/9/fiscal-receipt/"):
            self.assertFalse(product_blocked(path, "online_ordering"), path)

    def test_product_lookup_fails_closed(self):
        tenant = SimpleNamespace(id=999999, plan=SimpleNamespace(code="pro"))
        # DB access is forbidden in SimpleTestCase -> lookup raises ->
        # most restricted product, never full_pos.
        self.assertEqual(tenant_product_code(tenant), "menu_whatsapp")
        self.assertEqual(tenant_product_code(None), "full_pos")


def _fake_session(paid=()):
    # Integration2 reconciliation (19 Dec): unified split basis =
    # balance + collected-by-same-mode (967a), which equals the original
    # total when the split is the only payer (c292 intent). The fake must
    # therefore carry the actual payment rows, not just a paid count --
    # the old fixture (balance shrunk, payments empty) described a state
    # no real session can be in.
    rows = [SimpleNamespace(split_mode=m, amount=Decimal(a), split_key=k,
                            paid_item_ids=[])
            for m, a, k in paid]
    payments = SimpleNamespace(
        all=lambda: list(rows),
        filter=lambda **kw: SimpleNamespace(
            count=lambda: sum(1 for r in rows
                              if r.split_mode == kw.get("split_mode")),
            values_list=lambda *a, **k: [
                r.split_key for r in rows
                if r.split_mode == kw.get("split_mode")]),
    )
    return SimpleNamespace(payments=payments)


class SplitMathTests(SimpleTestCase):
    def test_equal_shares_from_total_not_shrinking_balance(self):
        bill = {"total": Decimal("100.00"), "balance": Decimal("75.00"),
                "rounds": [], "billable_rounds": []}
        fake = _fake_session(paid=[("equal", "25.00", "equal:1/4")])
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(fake, "equal", shares=4)
        self.assertEqual([s["amount"] for s in out["shares"]],
                         ["25.00", "25.00", "25.00", "25.00"])
        self.assertTrue(out["shares"][0]["paid"])

    def test_seat_shares_from_total_not_balance(self):
        item = SimpleNamespace(is_voided=False, is_comped=False, seat=1,
                               subtotal=Decimal("50.00"), id=1)
        item2 = SimpleNamespace(is_voided=False, is_comped=False, seat=2,
                                subtotal=Decimal("50.00"), id=2)
        rnd = SimpleNamespace(items=SimpleNamespace(all=lambda: [item, item2]))
        bill = {"total": Decimal("100.00"), "balance": Decimal("50.00"),
                "rounds": [rnd], "billable_rounds": [rnd]}
        fake = _fake_session(paid=[("seat", "50.00", "seat:1")])
        with mock.patch.object(svc, "bill", return_value=bill):
            out = svc.split_preview(fake, "seat")
        self.assertEqual([s["amount"] for s in out["seats"]],
                         ["50.00", "50.00"])
        self.assertTrue(out["seats"][0]["paid"])

    def test_duplicate_item_split_refused(self):
        bill = {"total": Decimal("100.00"), "balance": Decimal("100.00"),
                "rounds": [], "billable_rounds": []}
        with mock.patch.object(svc, "bill", return_value=bill):
            with self.assertRaises(svc.SessionError):
                svc.split_preview(_fake_session(), "item", item_ids=[5, 5])


class SharedWalletGuardTests(SimpleTestCase):
    @override_settings(SHARED_WALLET_ENABLED=False)
    def test_journal_posts_refused_when_licence_off(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError
        with self.assertRaises(WalletError):
            sw.post_order_payment(tenant_id=1, customer_id=1,
                                  amount="10.00", group_key="x1")
        with self.assertRaises(WalletError):
            sw.post_refund(tenant_id=1, customer_id=1,
                           amount="10.00", group_key="x2")

    @override_settings(SHARED_WALLET_ENABLED=True)
    def test_journal_posts_refuse_non_positive(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError
        for amount in ("0", "-10.00", "nan", "inf"):
            with self.assertRaises(WalletError, msg=amount):
                sw.post_order_payment(tenant_id=1, customer_id=1,
                                      amount=amount, group_key="x3")


class ReservationCapacityTests(SimpleTestCase):
    def test_capacity_check_fails_closed(self):
        from sales.views import LeadViewSet
        tenant = SimpleNamespace(id=1, schema_name="public")
        out = LeadViewSet()._slot_would_oversell(tenant, None, 2)
        self.assertEqual(out, {"detail": "capacity_check_failed"})


class DriverReverificationTests(SimpleTestCase):
    def test_plate_change_after_approval_forces_reverification(self):
        from unittest.mock import MagicMock
        from rest_framework.test import APIRequestFactory, force_authenticate
        from accounts.models import Customer
        from accounts.views import DriverRegisterView

        c = Customer(id=7, name="Rider", phone="+212600000007",
                     driver_vehicle_type="motorbike", driver_plate="OLD-1",
                     driver_verification_status="approved", is_driver=True,
                     driver_approved=True, is_driver_online=True)
        c.save = MagicMock()
        req = APIRequestFactory().post(
            "/api/driver/register/", {"plate": "NEW-9"}, format="json")
        req.session = {}
        force_authenticate(req, user=c)
        resp = DriverRegisterView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(c.driver_verification_status, "pending")
        self.assertFalse(c.is_driver_online)
