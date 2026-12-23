"""Kepoli next15 Track A: settlement id strictness + guard bucketing.

Fresh: AdminFundTenantView / _resolve_settlement_customer (cash
top-up + settle-commission) / AdminTenantCustomerLinkView int()-
truncated tenant/customer ids (1.9/True funded, topped up, settled
or linked tenant/customer 1) and str()-coerced note/reference text
(a list landed in the ledger/audit as "['x']"). Strict positive-int
ids (digit strings still parse) + strict text, 400 before any
query/credit/link.
Carried (guard bucketing): billing_blocked blocked public GETs of
categories/dishes/super-categories while suspended but left
dish-options/option-groups (same public menu surface, shared
bucket) readable. They join _PUBLIC_MENU_PREFIXES: anonymous GET
blocked, owner builder mutations still open (middleware carve-out
uses the same tuple). Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase


class SettlementIdStrictTests(SimpleTestCase):
    def _resolve(self, tenant_id, customer_id):
        from accounts.views import _resolve_settlement_customer

        with patch("tenancy.models.Tenant") as tenant_model, \
                patch("accounts.wallet_service.resolve_partner_customer",
                      return_value=SimpleNamespace(id=9)) as resolve:
            tenant_model.objects.filter.return_value.exists.return_value = True
            result, error = _resolve_settlement_customer(tenant_id, customer_id)
        return result, error, tenant_model, resolve

    def test_bad_tenant_ids_rejected_before_query(self):
        for bad in (1.9, True, "1.9", 0, -1, [7], {"id": 7}, None, ""):
            with self.subTest(tenant_id=bad):
                result, error, tenant_model, resolve = self._resolve(bad, None)
                self.assertIsNone(result)
                self.assertEqual(error.status_code, 400)
                tenant_model.objects.filter.assert_not_called()
                resolve.assert_not_called()

    def test_bad_customer_ids_rejected(self):
        for bad in (9.9, True, "9.9", 0, -9, [9]):
            with self.subTest(customer_id=bad):
                result, error, _t, _r = self._resolve(7, bad)
                self.assertIsNone(result)
                self.assertEqual(error.status_code, 400)

    def test_valid_ids_still_resolve(self):
        result, error, _t, _r = self._resolve("7", "9")
        self.assertEqual(result, 9)
        self.assertIsNone(error)
        result, error, _t, _r = self._resolve(7, None)
        self.assertEqual(result, 9)
        self.assertIsNone(error)


class FundTenantStrictTests(SimpleTestCase):
    def _post(self, data):
        from accounts.views import AdminFundTenantView

        tx = SimpleNamespace(amount="10.00", balance_after="10.00")
        with patch("accounts.wallet_service.credit_tenant_float",
                   return_value=tx) as credit, \
                patch("accounts.models.TenantFloatTransaction") as float_tx, \
                patch("accounts.views.log_admin_action"):
            float_tx.objects.filter.return_value.exists.return_value = False
            request = SimpleNamespace(data=data, user=SimpleNamespace(id=1))
            response = AdminFundTenantView().post(request)
        return response, credit

    def test_bad_id_and_text_rejected_before_credit(self):
        base = {"tenant_id": 7, "amount": "10", "reference": "R1"}
        for override in ({"tenant_id": 1.9}, {"tenant_id": True},
                         {"tenant_id": "1.9"}, {"note": ["x"]},
                         {"reference": ["R1"]},
                         {"idempotency_key": ["k"]}):
            with self.subTest(override=override):
                response, credit = self._post({**base, **override})
                self.assertEqual(response.status_code, 400)
                credit.assert_not_called()

    def test_valid_fund_still_credits(self):
        response, credit = self._post(
            {"tenant_id": "7", "amount": "10", "reference": "R1",
             "note": "cash"})
        self.assertEqual(response.status_code, 200)
        credit.assert_called_once()
        self.assertEqual(credit.call_args.args[0], 7)


class LinkCustomerStrictTests(SimpleTestCase):
    def _post(self, data):
        from accounts.views import AdminTenantCustomerLinkView

        tenant = SimpleNamespace(id=7, slug="demo")
        customer = SimpleNamespace(id=9, is_suspended=False)
        with patch("tenancy.models.Tenant") as tenant_model, \
                patch("accounts.models.Customer") as customer_model, \
                patch("accounts.models.TenantCustomerLink") as link_model, \
                patch("accounts.views.log_admin_action"):
            tenant_model.objects.get.return_value = tenant
            customer_model.objects.get.return_value = customer
            link_model.objects.filter.return_value.exists.return_value = False
            link_model.objects.create.return_value = SimpleNamespace(
                id=3, linked_at=MagicMock(isoformat=lambda: "2026-12-23"))
            request = SimpleNamespace(data=data, user=SimpleNamespace(id=1))
            response = AdminTenantCustomerLinkView().post(request, 7)
        return response, customer_model, link_model

    def test_bad_customer_id_and_note_rejected_before_link(self):
        for data in ({"customer_id": 1.9}, {"customer_id": True},
                     {"customer_id": "1.9"},
                     {"customer_id": 9, "note": ["x"]}):
            with self.subTest(data=data):
                response, customer_model, link_model = self._post(data)
                self.assertEqual(response.status_code, 400)
                link_model.objects.create.assert_not_called()

    def test_valid_link_still_created(self):
        response, _c, link_model = self._post(
            {"customer_id": "9", "note": "owner"})
        self.assertEqual(response.status_code, 201)
        link_model.objects.create.assert_called_once()


class GuardBucketingTests(SimpleTestCase):
    def test_menu_option_reads_blocked_while_suspended(self):
        from sales.billing import billing_blocked

        for path in ("/api/dish-options/", "/api/dish-options/3/",
                     "/api/option-groups/", "/api/option-groups/2/",
                     "/api/categories/", "/api/dishes/"):
            with self.subTest(path=path):
                self.assertTrue(billing_blocked(path, "GET"))
        # Owner builder mutations on the same viewsets stay open.
        for path in ("/api/dish-options/", "/api/option-groups/2/"):
            with self.subTest(path=path):
                self.assertFalse(billing_blocked(path, "POST"))
                self.assertFalse(billing_blocked(path, "PATCH"))
