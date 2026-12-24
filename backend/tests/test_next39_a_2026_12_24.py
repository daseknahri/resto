"""Kepoli next39 Track A: sales/views body shape + provision text.

Carried (next38 residual): non-object JSON bodies outside
billing_views still crashed ``request.data.get`` (500) on the
provision-lead update, admin tenant-delivery PATCH and tier
downgrade doors, and on the public activation-resend door (which
must stay generic, never leak). Non-object bodies now refuse
cleanly (generic 200 on the resend door).
Fresh: provision ``domain_suffix`` / ``requested_slug`` and lead
``table_slug`` non-strings were str()-coerced / passed through
instead of refusing before any provisioning or booking work.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


class Next39ATests(TransactionTestCase):
    def test_nonobject_body_sales_doors_refused_not_crash(self):
        from sales.views import (
            AdminTenantDeliveryView, ProvisionLeadViewSet,
            SelfServiceResendActivationView, TierDowngradeView)

        for bad in ([{"x": 1}], "provision", 123, True):
            with self.subTest(body=bad):
                resp = ProvisionLeadViewSet().update(
                    SimpleNamespace(data=bad, user=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                resp = AdminTenantDeliveryView().patch(
                    SimpleNamespace(data=bad, user=None), tenant_id=999999)
                self.assertEqual(resp.status_code, 400, resp.data)
                resp = TierDowngradeView().post(SimpleNamespace(
                    data=bad, user=None, tenant=SimpleNamespace(id=1)))
                self.assertEqual(resp.status_code, 400, resp.data)
                # Anti-enumeration: resend stays the generic 200.
                resp = SelfServiceResendActivationView().post(
                    SimpleNamespace(data=bad))
                self.assertEqual(resp.status_code, 200, resp.data)
                self.assertIn("sent a new link", resp.data.get("detail", ""))

    def test_provision_text_lanes_nonstring_refused(self):
        from sales.views import ProvisionLeadViewSet

        for data in ({"domain_suffix": ["example.com"]},
                     {"domain_suffix": 123},
                     {"requested_slug": ["chez-test"]},
                     {"requested_slug": True}):
            with self.subTest(data=data):
                view = ProvisionLeadViewSet()
                with patch.object(view, "get_object",
                                  return_value=MagicMock()), \
                        patch("sales.views.provision_lead") as prov:
                    resp = view.update(
                        SimpleNamespace(data=data, user=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                prov.assert_not_called()

    def test_lead_table_slug_nonstring_refused(self):
        from sales.views import LeadViewSet

        for bad in (["table-1"], 123, True, {"slug": "table-1"}):
            with self.subTest(table_slug=bad):
                resp = LeadViewSet().create(SimpleNamespace(
                    data={"table_slug": bad}, tenant=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_table_slug")
