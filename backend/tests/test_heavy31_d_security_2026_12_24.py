"""Kepoli heavy31 Track D security/privacy proof (red-first).

Residuals from heavy30-D + next39 A/C:
1. Wallet/admin note text lanes in accounts views
   (transfer/bonus/fund/topup/commission/link/credit/voucher):
   credit str()-coerced list note/idempotency into the ledger;
   the rest refused only AFTER recipient/customer/tenant lookup
   (or with no stable bad_<key> code), so garbage text probed
   existence first. All now refuse bad_<key> before lookup/mutation
   (licence/auth gates that already ran first still run first).
2. Menu wallet/drawer/staff note lanes: owner charge/topup,
   drawer transaction, shared-wallet reverse, staff clock-in
   (list note crashed .strip), staff payment, owner customer
   rating/notes (list notes crashed), waiter call, table-session
   staff reason/note/pay lanes str()-coerced or crashed.
   Drawer open/close + shared topup refused without a code.
3. Delivery-rating role lane: list/unknown role was str()-coerced
   and only refused after tenant+job+score lookup (existence
   oracle); now bad_role before any lookup. (Rating note lane is
   next39-C, not duplicated here.)
4. Non-object JSON bodies on remaining accounts/menu doors:
   a list/string/number body crashed request.data.get (500) on
   every door without an explicit guard. An object-only JSON
   parser is now the DRF default (no endpoint takes a list body),
   so every door refuses a clean 400 before handler code runs.
Wallet OFF throughout; no money moves in these tests.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase, override_settings

BAD = ["x"]


def req(data, **kw):
    kw.setdefault("user", SimpleNamespace(id=1, is_authenticated=True))
    kw.setdefault("query_params", {})
    kw.setdefault("tenant", None)
    return SimpleNamespace(data=data, **kw)


class AccountsWalletTextTests(TransactionTestCase):
    def assertBad(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def test_credit_note_idem_strict(self):
        from accounts.views import AdminCustomerCreditView

        for field in ("note", "idempotency_key"):
            with self.subTest(field=field):
                resp = AdminCustomerCreditView().post(
                    req({"amount": "10", field: BAD}), customer_id=1)
                self.assertBad(resp, f"bad_{field}")

    def test_bonus_fund_voucher_note_code(self):
        from accounts.views import (
            AdminFundTenantView, AdminWalletBonusView,
            AdminWalletVoucherView)

        resp = AdminWalletBonusView().post(
            req({"amount": "10", "note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = AdminWalletVoucherView().post(
            req({"amount": "10", "idempotency_key": BAD}))
        self.assertBad(resp, "bad_idempotency_key")
        resp = AdminFundTenantView().post(
            req({"tenant_id": 1, "reference": BAD}))
        self.assertBad(resp, "bad_reference")

    def test_topup_commission_link_before_lookup(self):
        from accounts.views import (
            AdminCashTopupView, AdminSettleCommissionView,
            AdminTenantCustomerLinkView)

        # No tenant/customer supplied: garbage text must refuse
        # before settlement-customer resolution, not after it.
        resp = AdminCashTopupView().post(req({"note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = AdminSettleCommissionView().post(
            req({"idempotency_key": BAD}))
        self.assertBad(resp, "bad_idempotency_key")
        # Unknown tenant: bad note wins over the 404 existence probe.
        resp = AdminTenantCustomerLinkView().post(
            req({"customer_id": 1, "note": BAD}), tenant_id=999999)
        self.assertBad(resp, "bad_note")

    @override_settings(WALLET_P2P_ENABLED=True)
    def test_transfer_text_before_recipient_lookup(self):
        from accounts.views import CustomerWalletTransferView

        sender = SimpleNamespace(id=1, is_suspended=False)
        with patch("accounts.views.customer_or_none",
                   return_value=sender):
            resp = CustomerWalletTransferView().post(req(
                {"recipient_phone": BAD, "amount": "10"}))
            self.assertBad(resp, "bad_recipient_phone")
            resp = CustomerWalletTransferView().post(req({
                "recipient_phone": "+212612345678", "amount": "10",
                "note": BAD}))
            self.assertBad(resp, "bad_note")

    def test_rating_role_before_lookup(self):
        from accounts.views import DeliveryRatingView

        for role in (BAD, "admin", 123, ""):
            with self.subTest(role=role):
                resp = DeliveryRatingView().post(
                    req({"role": role, "score": 5},
                        query_params={"restaurant": "nope"}),
                    order_number="ORD-1")
                self.assertBad(resp, "bad_role")


class MenuWalletDrawerStaffTextTests(TransactionTestCase):
    def assertBad(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def test_owner_wallet_charge_topup(self):
        from menu.views import OwnerWalletChargeView, OwnerWalletTopupView

        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), patch(
                       "menu.views._staff_clocked_in", return_value=True):
            resp = OwnerWalletChargeView().post(req({"note": BAD}))
            self.assertBad(resp, "bad_note")
            resp = OwnerWalletChargeView().post(
                req({"order_number": BAD}))
            self.assertBad(resp, "bad_order_number")
        resp = OwnerWalletTopupView().post(req({"note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = OwnerWalletTopupView().post(
            req({"idempotency_key": BAD}))
        self.assertBad(resp, "bad_idempotency_key")

    def test_drawer_lanes(self):
        from menu.views import (
            DrawerCloseView, DrawerOpenView, DrawerTransactionView)

        resp = DrawerOpenView().post(req({"note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = DrawerCloseView().post(
            req({"counted_total": "10", "note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = DrawerTransactionView().post(req({
            "kind": "pay_in", "amount": "10",
            "idempotency_key": "k1", "reason": BAD}))
        self.assertBad(resp, "bad_reason")
        resp = DrawerTransactionView().post(req({
            "kind": "pay_in", "amount": "10",
            "idempotency_key": BAD}))
        self.assertBad(resp, "bad_idempotency_key")

    def test_shared_wallet_reverse_and_topup_code(self):
        from menu.views import (
            OwnerSharedWalletReverseView, OwnerSharedWalletView)

        resp = OwnerSharedWalletView().post(
            req({"customer_id": 1, "note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = OwnerSharedWalletReverseView().post(
            req({"customer_id": 1, "topup_group_key": BAD}))
        self.assertBad(resp, "bad_topup_group_key")
        resp = OwnerSharedWalletReverseView().post(req({
            "customer_id": 1, "topup_group_key": "g1", "note": BAD}))
        self.assertBad(resp, "bad_note")

    def test_staff_clock_payment_rating_notes(self):
        from menu.views import (
            OwnerCustomerNotesView, OwnerCustomerRatingView,
            StaffClockInView, StaffOrderPaymentView)

        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), patch(
                       "menu.views._can_kitchen", return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True):
            resp = StaffClockInView().post(req({"note": BAD}))
            self.assertBad(resp, "bad_note")
            resp = StaffOrderPaymentView().post(req({
                "method": "cash", "amount": "10", "note": BAD}),
                order_id=999999)
            self.assertBad(resp, "bad_note")
            resp = StaffOrderPaymentView().post(req({
                "method": "cash", "amount": "10",
                "idempotency_key": BAD}), order_id=999999)
            self.assertBad(resp, "bad_idempotency_key")
            resp = OwnerCustomerRatingView().post(
                req({"score": 5, "note": BAD}), order_id=999999)
            self.assertBad(resp, "bad_note")
        resp = OwnerCustomerNotesView().patch(
            req({"notes": BAD}), customer_id=999999)
        self.assertBad(resp, "bad_notes")

    def test_waiter_call_and_table_session_staff(self):
        from menu.table_session_views import (
            StaffRoundConfirmView, StaffTableSessionActionView,
            StaffTableSessionPayView)
        from menu.waiter_views import WaiterCallCreateView

        resp = WaiterCallCreateView().post(
            req({"table": "t1", "note": BAD}))
        self.assertBad(resp, "bad_note")
        resp = WaiterCallCreateView().post(req({"table": BAD}))
        self.assertBad(resp, "bad_table")
        with patch("menu.table_session_views._staff_gate",
                   return_value=None):
            view = StaffRoundConfirmView()
            view.action = "reject"
            resp = view.post(req({"reason": BAD}), order_id=999999)
            self.assertBad(resp, "bad_reason")
            resp = StaffTableSessionActionView().post(
                req({"note": BAD}), session_id=999999, action="clean")
            self.assertBad(resp, "bad_note")
            resp = StaffTableSessionPayView().post(req({
                "method": "cash", "amount": "10", "note": BAD}),
                session_id=999999)
            self.assertBad(resp, "bad_note")
            resp = StaffTableSessionPayView().post(req({
                "method": "cash", "amount": "10", "split_key": BAD}),
                session_id=999999)
            self.assertBad(resp, "bad_split_key")


class NonObjectBodyParserTests(TransactionTestCase):
    def test_parser_rejects_nonobject_bodies(self):
        import io

        from rest_framework.exceptions import ParseError

        from config.parsers import ObjectJSONParser

        parser = ObjectJSONParser()
        for raw in (b'["x"]', b'"x"', b"123", b"true", b"null"):
            with self.subTest(raw=raw):
                with self.assertRaises(ParseError):
                    parser.parse(io.BytesIO(raw))
        self.assertEqual(
            parser.parse(io.BytesIO(b'{"a": 1}')), {"a": 1})

    def test_parser_is_drf_default_and_driver_door(self):
        from django.conf import settings

        from accounts.views import DriverJobStatusUpdateView
        from config.parsers import ObjectJSONParser

        defaults = settings.REST_FRAMEWORK["DEFAULT_PARSER_CLASSES"]
        self.assertIn("config.parsers.ObjectJSONParser", defaults)
        self.assertIn(ObjectJSONParser,
                      DriverJobStatusUpdateView.parser_classes)

    def test_public_menu_door_list_body_clean_400(self):
        from rest_framework.test import APIRequestFactory

        from menu.waiter_views import WaiterCallCreateView

        factory = APIRequestFactory()
        for raw in ('["x"]', '"x"', "123"):
            with self.subTest(raw=raw):
                request = factory.post(
                    "/api/waiter-call/", data=raw,
                    content_type="application/json")
                resp = WaiterCallCreateView.as_view()(request)
                self.assertEqual(resp.status_code, 400, resp.data)
        # Bodyless POST still reaches the handler ({}), not a
        # parse error: table_required, not "must be a JSON object".
        resp = WaiterCallCreateView.as_view()(
            factory.post("/api/waiter-call/"))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "table_required")
