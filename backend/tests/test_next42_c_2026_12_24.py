"""Kepoli next42 Track C: shared-wallet + resolve-token text lanes.

Carried (next41 residual): owner shared-wallet counter top-up/reverse
note/idempotency/reference/topup_group_key lanes str()-coerced garbage
into the ledger/dedup key, and int() truncated a bool/float
customer_id onto a real customer. Fresh: owner resolve-token
str()-coerced a non-string token and crashed (.get) on a non-object
body. Non-strings / non-object bodies now refuse bad_<key> before the
licence gate, any lookup or mutation; a clean shared-wallet body still
hits the licence gate (wallet OFF, nothing enabled).
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


def _req(data, tenant=None, user=None):
    return SimpleNamespace(data=data, tenant=tenant, user=user)


def _owner():
    return SimpleNamespace(
        id=1, is_authenticated=True, is_superuser=True,
        is_platform_admin=False, role="tenant_owner", tenant_id=999999)


class Next42CTests(TransactionTestCase):
    def test_shared_wallet_topup_text_refused_before_gate(self):
        from menu.views import OwnerSharedWalletView

        tenant = SimpleNamespace(id=999999, schema_name="n42c")
        cases = [
            ({"customer_id": 7, "amount": "10", "note": ["x"]},
             "bad_note"),
            ({"customer_id": 7, "amount": "10",
              "idempotency_key": {"k": 1}}, "bad_idempotency_key"),
            ({"customer_id": 7, "amount": "10", "reference": 123},
             "bad_reference"),
            ({"customer_id": True, "amount": "10"}, "bad_customer_id"),
            ({"customer_id": 1.9, "amount": "10"}, "bad_customer_id"),
            ({"customer_id": [7], "amount": "10"}, "bad_customer_id"),
        ]
        for data, code in cases:
            with self.subTest(code=code):
                resp = OwnerSharedWalletView().post(
                    _req(data, tenant, _owner()))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = OwnerSharedWalletView().post(
            _req(["not", "object"], tenant, _owner()))
        self.assertEqual(resp.status_code, 400, resp.data)
        # Clean body still stops at the licence gate: wallet OFF.
        resp = OwnerSharedWalletView().post(_req(
            {"customer_id": 7, "amount": "10"}, tenant, _owner()))
        self.assertEqual(resp.status_code, 403, resp.data)

    def test_shared_wallet_reverse_text_refused_before_gate(self):
        from menu.views import OwnerSharedWalletReverseView

        tenant = SimpleNamespace(id=999999, schema_name="n42c")
        cases = [
            ({"customer_id": 7, "topup_group_key": ["k"]},
             "bad_topup_group_key"),
            ({"customer_id": 7, "topup_group_key": "k",
              "idempotency_key": 123}, "bad_idempotency_key"),
            ({"customer_id": 7, "topup_group_key": "k",
              "note": ["x"]}, "bad_note"),
            ({"customer_id": 7.5, "topup_group_key": "k"},
             "bad_customer_id"),
        ]
        for data, code in cases:
            with self.subTest(code=code):
                resp = OwnerSharedWalletReverseView().post(
                    _req(data, tenant, _owner()))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = OwnerSharedWalletReverseView().post(
            _req("nope", tenant, _owner()))
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_resolve_token_text_refused(self):
        from menu.views import OwnerWalletResolveTokenView

        tenant = SimpleNamespace(id=999999, schema_name="n42c")
        for data in ({"token": ["t"]}, {"token": 123}, ["t"], "t"):
            with self.subTest(data=data):
                resp = OwnerWalletResolveTokenView().post(
                    _req(data, tenant, _owner()))
                self.assertEqual(resp.status_code, 400, resp.data)
                if isinstance(data, dict):
                    self.assertEqual(resp.data.get("code"), "bad_token")
