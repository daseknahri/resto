"""Kepoli next63 Track C: shared-wallet view text bounds.

Fresh (next62 C residual): the owner shared-wallet views
truncated raw idempotency_key/reference/note/topup_group_key
view-side ([:100]/[:160]/[:200]) before the service, so two
distinct keys sharing a prefix collapsed onto one dedup lane
and overlong reference/note silently stored cut. Refuse
overlong with bad_<field> before the licence gate, never
truncate; at-bound text still reaches the gate (wallet OFF).
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


def _req(data, tenant, user):
    return SimpleNamespace(data=data, tenant=tenant, user=user)


def _owner():
    return SimpleNamespace(
        id=1, is_authenticated=True, is_superuser=True,
        is_platform_admin=False, role="tenant_owner",
        tenant_id=999999)


class Next63CTests(TransactionTestCase):
    def test_topup_overlong_refused_before_gate(self):
        from menu.views import OwnerSharedWalletView

        tenant = SimpleNamespace(id=999999, schema_name="n63c")
        cases = [
            ({"customer_id": 7, "amount": "10",
              "idempotency_key": "k" * 101}, "bad_idempotency_key"),
            ({"customer_id": 7, "amount": "10",
              "reference": "r" * 101}, "bad_reference"),
            ({"customer_id": 7, "amount": "10",
              "note": "n" * 201}, "bad_note"),
        ]
        for data, code in cases:
            with self.subTest(code=code):
                resp = OwnerSharedWalletView().post(
                    _req(data, tenant, _owner()))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        # At-bound text is not refused for length: licence gate.
        resp = OwnerSharedWalletView().post(_req(
            {"customer_id": 7, "amount": "10",
             "idempotency_key": "k" * 100,
             "reference": "r" * 100, "note": "n" * 200},
            tenant, _owner()))
        self.assertEqual(resp.status_code, 403, resp.data)

    def test_reverse_overlong_refused_before_gate(self):
        from menu.views import OwnerSharedWalletReverseView

        tenant = SimpleNamespace(id=999999, schema_name="n63c")
        cases = [
            ({"customer_id": 7,
              "topup_group_key": "g" * 161}, "bad_topup_group_key"),
            ({"customer_id": 7, "topup_group_key": "g",
              "idempotency_key": "k" * 101}, "bad_idempotency_key"),
            ({"customer_id": 7, "topup_group_key": "g",
              "note": "n" * 201}, "bad_note"),
        ]
        for data, code in cases:
            with self.subTest(code=code):
                resp = OwnerSharedWalletReverseView().post(
                    _req(data, tenant, _owner()))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = OwnerSharedWalletReverseView().post(_req(
            {"customer_id": 7, "topup_group_key": "g" * 160,
             "idempotency_key": "k" * 100, "note": "n" * 200},
            tenant, _owner()))
        self.assertEqual(resp.status_code, 403, resp.data)
