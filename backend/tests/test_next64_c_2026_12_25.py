"""Kepoli next64 Track C: shared-wallet group-key overflow.

Fresh (next63 C residual): the views construct the journal
group key as countertopup:<schema>:<raw<=100> and
countertopup-rev:<schema>:<original<=160>, which exceeds the
160-char journal bound for a long schema/raw/original, so the
service refused a legitimate at-bound top-up and made reversal
of a long-key top-up impossible. Short keys keep the exact
legacy form (replay parity); overlong constructions hash to a
distinct bounded form, never truncate/collapse. Wallet OFF
(gate mocked only to capture the constructed key).
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase


def _req(data, tenant, user):
    return SimpleNamespace(data=data, tenant=tenant, user=user)


def _owner():
    return SimpleNamespace(
        id=1, is_authenticated=True, is_superuser=True,
        is_platform_admin=False, role="tenant_owner",
        tenant_id=999999)


class Next64CTests(TransactionTestCase):
    def _topup_key(self, schema, raw):
        from accounts import shared_wallet as sw
        from menu.views import OwnerSharedWalletView

        captured = {}

        def fake_topup(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(amount="10.00",
                                   balance_after="10.00"), []

        tenant = SimpleNamespace(id=999999, schema_name=schema)
        with patch.object(sw, "enabled", return_value=True), \
                patch.object(sw, "counter_topup", fake_topup), \
                patch.object(sw, "owner_settlement_balance",
                             return_value="0.00"):
            resp = OwnerSharedWalletView().post(_req(
                {"customer_id": 7, "amount": "10",
                 "idempotency_key": raw}, tenant, _owner()))
        self.assertEqual(resp.status_code, 201, resp.data)
        return captured["idempotency_key"]

    def _reverse_key(self, schema, original):
        from accounts import shared_wallet as sw
        from menu.views import OwnerSharedWalletReverseView

        captured = {}

        def fake_reverse(**kwargs):
            captured.update(kwargs)
            return SimpleNamespace(amount="10.00",
                                   balance_after="0.00"), []

        tenant = SimpleNamespace(id=999999, schema_name=schema)
        with patch.object(sw, "enabled", return_value=True), \
                patch.object(sw, "reverse_counter_topup",
                             fake_reverse), \
                patch.object(sw, "owner_settlement_balance",
                             return_value="0.00"):
            resp = OwnerSharedWalletReverseView().post(_req(
                {"customer_id": 7, "amount": "10",
                 "topup_group_key": original}, tenant, _owner()))
        self.assertEqual(resp.status_code, 201, resp.data)
        return captured["idempotency_key"]

    def test_long_topup_key_bounded_distinct_deterministic(self):
        schema = "s" * 63
        key1 = self._topup_key(schema, "k" * 99 + "1")
        key2 = self._topup_key(schema, "k" * 99 + "2")
        self.assertLessEqual(len(key1), 160)
        self.assertNotEqual(key1, key2)
        self.assertEqual(key1, self._topup_key(schema, "k" * 99 + "1"))

    def test_long_reverse_key_bounded_distinct(self):
        schema = "s" * 40
        key1 = self._reverse_key(schema, "g" * 159 + "1")
        key2 = self._reverse_key(schema, "g" * 159 + "2")
        self.assertLessEqual(len(key1), 160)
        self.assertNotEqual(key1, key2)
        self.assertEqual(
            key1, self._reverse_key(schema, "g" * 159 + "1"))

    def test_short_keys_keep_legacy_form(self):
        self.assertEqual(self._topup_key("n64c", "abc"),
                         "countertopup:n64c:abc")
        self.assertEqual(self._reverse_key("n64c", "grp1"),
                         "countertopup-rev:n64c:grp1")
