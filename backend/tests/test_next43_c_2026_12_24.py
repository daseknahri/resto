"""Kepoli next43 Track C: settlement + voucher-mint strict after gate.

Carried (next42 residual): the shared-wallet settlement payout
(method/reference/idempotency_key in the service lane, tenant/amount
in the view) and the admin voucher mint (note/count/expiry/
idempotency_key) str()/int()-coerced, clamped or truncated garbage --
but only AFTER their licence gates, which stay first: while the
wallet is OFF a clean (and a garbage) body still stops at the gate
with 403, nothing enabled. With the licence flags on (test override
only), garbage refuses bad_<key> before any lookup or mutation and
clean bodies still work.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase, override_settings


def _req(data, user=None):
    return SimpleNamespace(data=data, user=user or SimpleNamespace(id=1))


class Next43CTests(TransactionTestCase):
    def test_gate_first_wallet_off_clean_and_garbage_403(self):
        from accounts.views import (
            AdminSharedWalletSettlementView, AdminWalletVoucherView)

        with override_settings(SHARED_WALLET_ENABLED=False,
                               WALLET_REAL_MONEY_ENABLED=False):
            for data in ({"tenant_id": 7, "amount": "10.00",
                          "idempotency_key": "k1"},
                         {"tenant_id": [7], "amount": "x",
                          "method": ["cash"]},
                         ["not", "object"]):
                with self.subTest(settlement=data):
                    resp = AdminSharedWalletSettlementView().post(_req(data))
                    self.assertEqual(resp.status_code, 403, resp.data)
            for data in ({"amount": "20.00", "count": 1},
                         {"amount": "20.00", "count": "x",
                          "note": ["x"]},
                         ["not", "object"]):
                with self.subTest(voucher=data):
                    resp = AdminWalletVoucherView().post(_req(data))
                    self.assertEqual(resp.status_code, 403, resp.data)

    @override_settings(SHARED_WALLET_ENABLED=True,
                       WALLET_REAL_MONEY_ENABLED=True)
    def test_settlement_strict_after_gate(self):
        from accounts.models import OwnerSettlementPayout
        from accounts.views import AdminSharedWalletSettlementView

        clean = {"tenant_id": 999999, "amount": "10.00",
                 "idempotency_key": "n43c-settle", "method": "cash",
                 "reference": "ref-1"}
        cases = [
            ({**clean, "tenant_id": True}, "bad_tenant_id"),
            ({**clean, "tenant_id": 7.9}, "bad_tenant_id"),
            ({**clean, "tenant_id": [7]}, "bad_tenant_id"),
            ({**clean, "tenant_id": 0}, "bad_tenant_id"),
            ({**clean, "amount": "10.015"}, "bad_amount"),
            ({**clean, "amount": True}, "bad_amount"),
            ({**clean, "amount": ["10"]}, "bad_amount"),
            ({**clean, "amount": "0"}, "bad_amount"),
            ({**clean, "idempotency_key": ["k"]},
             "bad_idempotency_key"),
            ({**clean, "idempotency_key": ""}, "bad_idempotency_key"),
            ({**clean, "idempotency_key": "k" * 200},
             "bad_idempotency_key"),
            ({**clean, "method": ["cash"]}, "bad_method"),
            ({**clean, "method": "card"}, "bad_method"),
            ({**clean, "method": 123}, "bad_method"),
            ({**clean, "reference": ["r"]}, "bad_reference"),
            ({**clean, "reference": "r" * 161}, "bad_reference"),
        ]
        for data, code in cases:
            with self.subTest(code=code, data=data):
                resp = AdminSharedWalletSettlementView().post(_req(data))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = AdminSharedWalletSettlementView().post(
            _req(["not", "object"]))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(OwnerSettlementPayout.objects.count(), 0)
        # Clean body passes strict and reaches the balance check
        # (nothing owed to this tenant -> service refusal, no bad_*).
        resp = AdminSharedWalletSettlementView().post(_req(clean))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertNotIn("bad_", str(resp.data.get("code") or ""))

    @override_settings(SHARED_WALLET_ENABLED=True,
                       WALLET_REAL_MONEY_ENABLED=True)
    def test_settlement_service_strict_after_gate(self):
        from accounts import shared_wallet as sw
        from accounts.models import OwnerSettlementPayout, SharedWalletEntry
        from accounts.wallet_service import WalletError

        cases = [
            {"method": "card"},
            {"method": ["cash"]},
            {"reference": ["r"]},
            {"reference": "r" * 161},
            {"idempotency_key": ["k"]},
            {"idempotency_key": ""},
            {"idempotency_key": "k" * 200},
            {"amount": "10.015"},
            {"amount": True},
        ]
        for index, override in enumerate(cases):
            tenant_id = 910000 + index
            SharedWalletEntry.objects.create(
                group_key=f"n43c-seed-{index}", kind="order_payment",
                account="owner_settlement", signed_amount="100.00",
                tenant_id=tenant_id)
            kwargs = {"tenant_id": tenant_id, "amount": "10.00",
                      "idempotency_key": f"n43c-svc-{index}",
                      "method": "cash", "reference": "ref"}
            kwargs.update(override)
            with self.subTest(override=override):
                with self.assertRaises(WalletError):
                    sw.record_owner_payout(**kwargs)
        self.assertEqual(OwnerSettlementPayout.objects.count(), 0)
        # Clean service payout still works against a seeded balance
        # (real tenant: the audit row FKs to it).
        from tenancy.models import Plan, Tenant
        plan, _ = Plan.objects.get_or_create(
            code="growth", defaults={"name": "Growth"})
        tenant = Tenant(schema_name="n43cclean", name="N43c Clean",
                        slug="n43cclean", plan=plan)
        tenant.auto_create_schema = False
        tenant.save()
        SharedWalletEntry.objects.create(
            group_key="n43c-seed-clean", kind="order_payment",
            account="owner_settlement", signed_amount="100.00",
            tenant_id=tenant.id)
        payout, balance = sw.record_owner_payout(
            tenant_id=tenant.id, amount="40.00",
            idempotency_key="n43c-svc-clean", method="bank_transfer",
            reference="wire-1")
        self.assertEqual(str(balance), "60.00")
        self.assertEqual(payout.method, "bank_transfer")

    @override_settings(WALLET_REAL_MONEY_ENABLED=True)
    def test_voucher_mint_strict_after_gate(self):
        from accounts.models import WalletVoucher
        from accounts.views import AdminWalletVoucherView

        clean = {"amount": "20.00", "count": 1, "note": "Promo",
                 "idempotency_key": "n43c-voucher"}
        cases = [
            ({**clean, "amount": "20.015"}, "bad_amount"),
            ({**clean, "note": ["x"]}, "bad_note"),
            ({**clean, "note": 123}, "bad_note"),
            ({**clean, "note": "x" * 201}, "bad_note"),
            ({**clean, "count": 0}, "bad_count"),
            ({**clean, "count": 51}, "bad_count"),
            ({**clean, "count": 2.5}, "bad_count"),
            ({**clean, "count": True}, "bad_count"),
            ({**clean, "count": "x"}, "bad_count"),
            ({**clean, "count": [2]}, "bad_count"),
            ({**clean, "expires_days": 0}, "bad_expires_days"),
            ({**clean, "expires_days": 1.5}, "bad_expires_days"),
            ({**clean, "expires_days": True}, "bad_expires_days"),
            ({**clean, "expires_days": "x"}, "bad_expires_days"),
            ({**clean, "expires_days": 99999}, "bad_expires_days"),
            ({**clean, "expires_at": 123}, "bad_expires_at"),
            ({**clean, "expires_at": ["2030-01-01"]},
             "bad_expires_at"),
            ({**clean, "idempotency_key": ["k"]},
             "bad_idempotency_key"),
            ({**clean, "idempotency_key": 123},
             "bad_idempotency_key"),
            ({**clean, "idempotency_key": "k" * 129},
             "bad_idempotency_key"),
        ]
        for data, code in cases:
            with self.subTest(code=code, data=data):
                resp = AdminWalletVoucherView().post(_req(data))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), code)
        resp = AdminWalletVoucherView().post(_req(["not", "object"]))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(WalletVoucher.objects.count(), 0)
