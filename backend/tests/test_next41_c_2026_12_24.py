"""Kepoli next41 Track C: menu wallet/drawer/staff note text lanes.

Carried (next40 residual): menu wallet/drawer/staff note lanes were
not swept. Drawer open/txn str()-coerced a list note/reason into
"['x']" and a list idempotency_key into its repr dedup key; drawer
close crashed (list has no .strip) on a non-string note; owner
wallet top-up/charge str()-coerced note/idempotency_key (and charge
token/order_number) garbage into the ledger/dedup key. Non-strings
now refuse bad_<key> before any lookup or mutation. Wallet OFF
(the charge/topup guards sit before any money path).
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


def _req(data, tenant=None, user=None):
    return SimpleNamespace(data=data, tenant=tenant, user=user)


class Next41CTests(TransactionTestCase):
    def test_drawer_text_nonstring_refused(self):
        from menu.views import (DrawerCloseView, DrawerOpenView,
                                DrawerTransactionView)

        cases = [
            (DrawerOpenView, {"opening_float": "10", "note": ["x"]},
             "bad_note"),
            (DrawerCloseView, {"counted_total": "10", "note": ["x"]},
             "bad_note"),
            (DrawerCloseView, {"counted_total": "10", "note": 123},
             "bad_note"),
            (DrawerTransactionView,
             {"kind": ["pay_in"], "amount": "5"}, "bad_kind"),
            (DrawerTransactionView,
             {"kind": "pay_in", "amount": "5", "reason": ["milk"]},
             "bad_reason"),
            (DrawerTransactionView,
             {"kind": "pay_in", "amount": "5",
              "idempotency_key": ["k"]}, "bad_idempotency_key"),
        ]
        for view, data, code in cases:
            with self.subTest(view=view.__name__, code=code):
                resp = view().post(_req(data))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_owner_topup_text_nonstring_refused(self):
        from menu.views import OwnerWalletTopupView

        tenant = SimpleNamespace(id=999999, schema_name="n41c")
        for data, code in (
                ({"amount": "10", "note": ["paid"]}, "bad_note"),
                ({"amount": "10", "idempotency_key": ["k"]},
                 "bad_idempotency_key"),
                ({"amount": "10", "note": 123}, "bad_note")):
            with self.subTest(data=data):
                resp = OwnerWalletTopupView().post(_req(data, tenant))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)

    def test_owner_charge_text_nonstring_refused(self):
        from menu.views import OwnerWalletChargeView

        tenant = SimpleNamespace(id=999999, schema_name="n41c")
        user = SimpleNamespace(
            id=1, is_authenticated=True, is_superuser=True,
            is_platform_admin=False, role="tenant_owner", tenant_id=999999)
        for data, code in (
                ({"token": ["t"], "amount": "10"}, "bad_token"),
                ({"token": "t", "amount": "10",
                  "order_number": ["O1"]}, "bad_order_number"),
                ({"token": "t", "amount": "10", "note": ["x"]},
                 "bad_note"),
                ({"token": "t", "amount": "10",
                  "idempotency_key": 123}, "bad_idempotency_key")):
            with self.subTest(data=data):
                resp = OwnerWalletChargeView().post(
                    _req(data, tenant, user))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
