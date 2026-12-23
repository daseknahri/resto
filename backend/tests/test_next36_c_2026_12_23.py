"""Kepoli next36 Track C: code/address/payment strict sweep.

Carried (next35 residual): pickup/handover/return/delivery codes
str()-coerced a JSON number (1234 matched the digit string "1234"),
marketplace payment_method str()-coerced garbage into a silent
non-cash lane, and address-book text fields stored reprs
("['Home']"). Codes now only match as real strings (a non-string
code is a wrong code and counts toward lockout), payment_method
refuses bad_payment_method, address-book fields refuse bad_<key>.
Fresh: voucher redeem str()-coerced a numeric code (12345678
matched a digit voucher) -- refused bad_code before the wallet
gate. Wallet OFF (string voucher code still hits the licence gate).
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase


class Next36CTests(TransactionTestCase):
    def test_strict_code_text_numeric_never_matches(self):
        from accounts.views import _strict_code_text

        self.assertEqual(_strict_code_text({"code": " 1234 "}, "code"),
                         "1234")
        self.assertEqual(_strict_code_text({}, "code"), "")
        self.assertEqual(
            _strict_code_text({"pickup_code": "",
                               "handover_code": "1234"},
                              "pickup_code", "handover_code"),
            "1234")
        for bad in (1234, 12.34, True, ["1234"], {"c": "1234"}):
            with self.subTest(code=bad):
                got = _strict_code_text({"code": bad}, "code")
                self.assertNotEqual(got, "1234")
                self.assertTrue(got)  # counts as a wrong-code attempt

    def test_marketplace_payment_method_nonstring_refused(self):
        from accounts.views import MarketplacePlaceOrderView
        from tenancy.models import Plan, Profile, Tenant

        plan, _ = Plan.objects.get_or_create(
            code="starter", defaults={"name": "Basic"})
        tenant = Tenant(
            schema_name="n36c-shop", name="n36c-shop",
            slug="n36c-shop", plan=plan)
        tenant.auto_create_schema = False
        tenant.lifecycle_status = Tenant.LifecycleStatus.ACTIVE
        tenant.save()
        Profile.objects.create(tenant=tenant, menu_only_mode=True)

        base = {"restaurant": "n36c-shop",
                "items": [{"dish_id": 1, "qty": 1}]}
        for bad in (["cash"], 123, {"m": "cash"}, True):
            with self.subTest(payment_method=bad):
                resp = MarketplacePlaceOrderView().post(
                    SimpleNamespace(
                        data={**base, "payment_method": bad},
                        user=None))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_payment_method")

    def test_address_book_text_nonstring_refused(self):
        from accounts.models import Customer
        from accounts.views import (
            CustomerSavedAddressDeleteView,
            CustomerSavedAddressListCreateView)

        customer = Customer(id=1)
        with patch("accounts.models.SavedAddress") as mock_sa:
            mock_sa.objects.filter.return_value.count.return_value = 0
            for payload in ({"address": 12345},
                            {"address": "Rue 1", "label": ["Home"]},
                            {"address": "Rue 1", "quarter": 12}):
                with self.subTest(payload=payload):
                    resp = CustomerSavedAddressListCreateView().post(
                        SimpleNamespace(data=payload, user=customer))
                    self.assertEqual(resp.status_code, 400, resp.data)
                    self.assertTrue(
                        str(resp.data.get("code", "")).startswith(
                            "bad_"), resp.data)
            mock_sa.objects.create.assert_not_called()

        addr = MagicMock()
        addr.pk = 5
        addr.label = "Home"
        addr.address = "Old address"
        addr.location_url = ""
        addr.lat = None
        addr.lng = None
        addr.quarter = ""
        addr.landmark = ""
        addr.floor = ""
        addr.instructions = ""
        addr.created_at.isoformat.return_value = (
            "2026-01-01T00:00:00+00:00")
        with patch("accounts.models.SavedAddress.objects") as objs:
            objs.get.return_value = addr
            resp = CustomerSavedAddressDeleteView().patch(
                SimpleNamespace(data={"label": ["Work"]},
                                user=customer),
                address_id=5)
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_label")
        addr.save.assert_not_called()

    def test_voucher_code_nonstring_refused_before_wallet_gate(self):
        from accounts.views import CustomerWalletRedeemVoucherView

        customer = SimpleNamespace(phone_verified=True)
        for bad in (12345678, ["ABCD1234"], True):
            with self.subTest(code=bad):
                resp = CustomerWalletRedeemVoucherView().post(
                    SimpleNamespace(data={"code": bad},
                                    user=customer))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_code")
        # A string code still reaches the wallet licence gate (OFF;
        # patched False so suite order cannot enable real money).
        with patch(
                "accounts.wallet_service.wallet_real_money_enabled",
                return_value=False):
            resp = CustomerWalletRedeemVoucherView().post(
                SimpleNamespace(data={"code": "ABCD1234"},
                                user=customer, META={}))
        self.assertEqual(resp.status_code, 403, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "wallet_real_money_disabled")
