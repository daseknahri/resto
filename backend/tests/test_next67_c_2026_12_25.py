"""Kepoli next67 Track C: admin delivery fee/payout plain-exact text.

Fresh: AdminCreateDeliveryJobView parsed explicit delivery_fee /
driver_payout with Decimal(str(...)) and no exactness check, so
respelled text (underscore 1_0, exponent 1e1, Arabic-Indic /
fullwidth digits) and sub-cent values (10.005) created a job at a
fee/payout never typed in plain exact form (the 2dp columns would
round sub-cent on save). Explicit caller money must be plain
exact decimal text (strings) / exact 2dp (JSON numbers); the
internal zone-tier auto-fee lane is untouched. Wallet OFF.
"""
from types import SimpleNamespace

from django.test import TransactionTestCase


class Next67CTests(TransactionTestCase):
    def _create(self, **kw):
        from accounts.views import AdminCreateDeliveryJobView

        data = {"tenant_id": 999999, "order_number": "N67C-FEE-1"}
        data.update(kw)
        return AdminCreateDeliveryJobView().post(
            SimpleNamespace(data=data, user=None))

    def test_respelled_or_subcent_fee_payout_refused(self):
        for kw in ({"delivery_fee": "1_0"}, {"delivery_fee": "1e1"},
                   {"delivery_fee": "\u0661\u0660"},
                   {"delivery_fee": "\uff11\uff10"},
                   {"delivery_fee": "10.005"},
                   {"delivery_fee": 10.005},
                   {"driver_payout": "7_5"}, {"driver_payout": "1e1"},
                   {"driver_payout": "\u0667\u0665"},
                   {"driver_payout": "7.505"},
                   {"driver_payout": 7.505}):
            with self.subTest(kw=kw):
                resp = self._create(**kw)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertIn("Invalid delivery_fee",
                              str(resp.data.get("detail")))

    def test_plain_fee_payout_reaches_order_gate(self):
        # Plain exact money passes fee validation and fails only at
        # the unreadable-order gate (404) -- behaviour unchanged.
        for kw in ({"delivery_fee": "10.00", "driver_payout": "7.50"},
                   {"delivery_fee": 10, "driver_payout": 7.5},
                   {"delivery_fee": "10.500"},
                   {}):
            with self.subTest(kw=kw):
                resp = self._create(**kw)
                self.assertEqual(resp.status_code, 404, resp.data)
