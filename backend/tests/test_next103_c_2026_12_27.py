"""Kepoli next103 Track C: driver/payout/P1.

Residuals checked: deleted-leg vs legacy-leg
indistinguishability and the settle clamp ambiguity stay
pinned (next102 C / next14-102), untouched. Fresh sibling:
control characters in payout reference/note/idempotency_key
(and hand-in note/idempotency_key) were stored verbatim -- an
internal newline breaks the reconciliation identity of the
reference, and a NUL byte crashes the row create (500) at the
money boundary. The customer-facing zone text got exactly
this belt in next97 A. Control characters refuse at entry,
before any row or debit; exact text still settles. Wallet OFF.
"""
import itertools
from decimal import Decimal

from django.test import TransactionTestCase
from django.utils import timezone

_phone_seq = itertools.count(600103010)
_ordn_seq = itertools.count(1)


class Next103CPayoutTextControlTests(TransactionTestCase):
    def _driver_with_earnings(self, payout="100"):
        from django.db.models import F

        from accounts.models import Customer, DeliveryJob

        driver = Customer.objects.create(
            name="Payout Driver",
            phone="+212" + str(next(_phone_seq)),
            phone_verified=True, is_driver=True)
        DeliveryJob.objects.create(
            tenant_id=1, order_number=f"ORD-N103-{next(_ordn_seq)}",
            driver=driver, status=DeliveryJob.Status.DELIVERED,
            driver_payout=Decimal(payout), delivered_at=timezone.now())
        Customer.objects.filter(pk=driver.id).update(
            wallet_balance=F("wallet_balance") + Decimal(payout))
        return driver

    def test_control_chars_refused_before_row_or_debit(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer, DriverPayout
        from accounts.wallet_service import WalletError

        driver = self._driver_with_earnings()
        cases = (
            {"reference": "TRF\n123"},
            {"reference": "TRF\x00123"},
            {"note": "paid\x7fcash"},
            {"note": "paid\tcash"},
            {"idempotency_key": "key\n1"},
            {"idempotency_key": "key\x001"},
        )
        for over in cases:
            with self.subTest(over=repr(over)):
                with self.assertRaises(WalletError):
                    record_driver_payout(driver.id, "10.00", **over)
        self.assertEqual(DriverPayout.objects.count(), 0)
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("100.00"))

    def test_exact_text_still_settles(self):
        from accounts.driver_service import record_driver_payout
        from accounts.models import Customer

        driver = self._driver_with_earnings()
        payout = record_driver_payout(
            driver.id, "10.00", reference="TRF-123",
            note="paid cash", idempotency_key="n103c-exact")
        self.assertEqual(payout.reference, "TRF-123")
        self.assertEqual(
            Customer.objects.get(pk=driver.id).wallet_balance,
            Decimal("90.00"))

    def test_handin_control_chars_refused_at_entry(self):
        from accounts.cash_service import (
            CashHandInError, initiate_handin)

        for over, code in (
                ({"note": "cash\nheld"}, "bad_note"),
                ({"note": "cash\x00held"}, "bad_note"),
                ({"idempotency_key": "key\t1"},
                 "bad_idempotency_key"),
                ({"idempotency_key": "key\x7f1"},
                 "bad_idempotency_key")):
            with self.subTest(over=repr(over)):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(999999, "10.00", **over)
                self.assertEqual(cm.exception.code, code)
