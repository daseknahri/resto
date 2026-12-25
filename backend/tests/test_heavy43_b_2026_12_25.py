"""Heavy43 B: respelled money amounts in mark-paid / wallet charge /
owner topup lanes (heavy36/37 sibling residual).

Heavy36/37-B refused Arabic-Indic/fullwidth/underscore digit
spellings in tip/fee/drawer/promo/loyalty/admin/staff-pay/session
money lanes (Decimal()/int() parse them onto an amount never typed
in ASCII), and every other admin money door goes through
parse_cent_exact_amount / _strict_money_value / QuantizedMoneyField,
which all refuse respellings. Three hand-rolled parsers were
missed: OwnerOrderMarkPaidView cash_amount/card_amount (real
cash/card tender legs recorded in the ledger), OwnerWalletChargeView
amount and OwnerWalletTopupView amount (wallet OFF incl. legacy --
no lane enabled, same shape as heavy36). Mark-paid also str()-
coerced a non-text idempotency_key (123 aliased the typed key
"123", ["k"] stored as "['k']"), unlike the charge/topup doors
which refuse bad_idempotency_key.
"""
from unittest.mock import MagicMock, patch

from django.core import signing
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from menu.views import (
    OwnerOrderMarkPaidView,
    OwnerWalletChargeView,
    OwnerWalletTopupView,
)

AR10 = "١٠"          # Arabic-Indic 10
FW10 = "１０"          # fullwidth 10
RESPELLED = (AR10, FW10, "1_0")


def _user():
    u = MagicMock()
    u.is_authenticated = True
    u.id = 5
    return u


class MarkPaidRespellingTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, data):
        req = self.factory.post("/api/owner/orders/7/mark-paid/", data,
                                format="json")
        req.user = _user()
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True), \
                patch("menu.views._cross_branch_response_for_order_id",
                      return_value=None):
            return OwnerOrderMarkPaidView.as_view()(req, order_id=7)

    def test_respelled_cash_or_card_amount_refused(self):
        for field in ("cash_amount", "card_amount"):
            for bad in RESPELLED:
                with self.subTest(field=field, bad=bad):
                    resp = self._post({field: bad,
                                       "idempotency_key": "h43b-1"})
                    self.assertEqual(resp.status_code, 400, resp.data)
                    self.assertEqual(resp.data.get("code"),
                                     f"invalid_{field.split('_')[0]}_amount")

    def test_clean_amount_still_parses(self):
        # Clean tender with no key reaches the key-required guard,
        # proving the amount itself parsed.
        resp = self._post({"cash_amount": "10.00"})
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "idempotency_key_required")

    def test_non_text_idempotency_key_refused_not_aliased(self):
        for bad in (123, ["k"], {"k": 1}, True):
            with self.subTest(bad=bad):
                resp = self._post({"cash_amount": "10.00",
                                   "idempotency_key": bad})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_idempotency_key")


class WalletChargeRespellingTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, amount):
        from accounts.views import _WALLET_PAY_SALT

        token = signing.dumps({"cid": None}, salt=_WALLET_PAY_SALT)
        req = self.factory.post(
            "/api/owner/wallet/charge/",
            {"token": token, "amount": amount}, format="json")
        req.user = _user()
        req.tenant = MagicMock(id=3, schema_name="h43b")
        with patch("menu.views._can_edit_tenant_order", return_value=True), \
                patch("menu.views._staff_clocked_in", return_value=True):
            return OwnerWalletChargeView.as_view()(req)

    def test_respelled_amount_refused(self):
        for bad in RESPELLED:
            with self.subTest(bad=bad):
                resp = self._post(bad)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"), "Invalid amount.")

    def test_clean_amount_still_parses(self):
        resp = self._post("0")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("detail"),
                         "Amount must be positive.")


class WalletTopupRespellingTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _post(self, amount):
        req = self.factory.post("/api/owner/wallet/topup/",
                                {"amount": amount}, format="json")
        req.user = _user()
        req.tenant = MagicMock(id=3, schema_name="h43b")
        partner = MagicMock(id=7)
        with patch("accounts.wallet_service.resolve_partner_customer",
                   return_value=partner), \
                patch("accounts.models.Customer") as mock_customer:
            mock_customer.objects.filter.return_value.exists.return_value = False
            return OwnerWalletTopupView.as_view()(req)

    def test_respelled_amount_refused(self):
        for bad in RESPELLED:
            with self.subTest(bad=bad):
                resp = self._post(bad)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("detail"), "Invalid amount.")

    def test_clean_amount_still_parses(self):
        resp = self._post("0")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("detail"),
                         "Amount must be positive.")
