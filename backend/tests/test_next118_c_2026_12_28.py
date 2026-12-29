"""Kepoli next118 Track C: driver/payout/P1.

Fresh sibling verified on base: payout reference/note/
idempotency_key and hand-in note/idempotency_key plain-text
shape judged (next103, C0/DEL controls refused), but a C1
control character (\\x80-\\x9f -- the settings-import
image_url rule next117) was stored verbatim at the money
boundary, breaking the reconciliation identity like the
newline next103 closed. C1 controls now refuse at entry,
before any row or debit; exact non-ASCII text still
settles. Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600118010)
_ordn_seq = itertools.count(1)


class Next118CPayoutTextC1ControlTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N118-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_c1_control_payout_text_refused_before_row_or_debit(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        cases = (
            {"reference": "TRF\x80123"},
            {"reference": "TRF\x9f123"},
            {"note": "paid\x85cash"},
            {"note": "paid\x80cash"},
            {"idempotency_key": "key\x801"},
            {"idempotency_key": "key\x9f1"},
        )
        for over in cases:
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "10.00", **over)
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_c1_control_handin_text_refused_at_entry(self):
        from accounts.cash_service import (
            CashHandInError, initiate_handin)

        for over, code in (
                ({"note": "cash\x80held"}, "bad_note"),
                ({"note": "cash\x9fheld"}, "bad_note"),
                ({"idempotency_key": "key\x851"},
                 "bad_idempotency_key"),
                ({"idempotency_key": "key\x801"},
                 "bad_idempotency_key")):
            with self.subTest(over=repr(over)):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(1, "10.00", tenant_id=1, **over)
                self.assertEqual(cm.exception.code, code)

    def test_exact_non_ascii_text_still_settles(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", reference="TRF-café-123",
            note="paid cash café", idempotency_key="n118c-exact")
        self.assertEqual(payout.reference, "TRF-café-123")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))
