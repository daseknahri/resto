"""Kepoli next112 Track C: driver/payout/P1.

Fresh sibling verified on base: confirm_handin (next59)
and initiate_handin (next60) got strict bounded ids, but
resolve_handin still filtered handin_id / driver_id /
tenant_id raw -- a float/True truncated onto another
hand-in, a garbage/huge id crashed (ValueError/overflow
500) instead of reading not_found, and a respelled
driver_id silently missed the ownership check shape.
Strict bounded ids (the _strict_entry_id shape) refuse
not_found before any lookup; clean ids still reach the
lookup. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next112CResolveHandinStrictIdTests(TransactionTestCase):
    def test_garbage_handin_id_refused_not_found(self):
        from accounts.cash_service import (
            CashHandInError, resolve_handin)

        for bad in (True, 1.9, 2 ** 63, 0, -3, "9" * 5000,
                    [5], None, "x", "+5", "٥", "", 5.0):
            with self.subTest(handin_id=str(bad)[:20]):
                with self.assertRaises(CashHandInError) as cm:
                    resolve_handin(bad, action="reject")
                self.assertEqual(cm.exception.code, "not_found")

    def test_garbage_driver_and_tenant_ids_refused(self):
        from accounts.cash_service import (
            CashHandInError, resolve_handin)

        for bad in (True, 1.9, 2 ** 63, 0, -3, "x", "+5",
                    "٥", [5]):
            with self.subTest(driver_id=str(bad)[:20]):
                with self.assertRaises(CashHandInError) as cm:
                    resolve_handin(5, action="cancel",
                                   driver_id=bad)
                self.assertEqual(cm.exception.code, "not_found")
            with self.subTest(tenant_id=str(bad)[:20]):
                with self.assertRaises(CashHandInError) as cm:
                    resolve_handin(5, action="reject",
                                   tenant_id=bad)
                self.assertEqual(cm.exception.code, "not_found")

    def test_clean_ids_still_reach_lookup(self):
        from accounts.cash_service import (
            CashHandInError, resolve_handin)

        for kwargs in ({"action": "reject"},
                       {"action": "cancel", "driver_id": 7},
                       {"action": "reject", "tenant_id": 7},
                       {"action": "cancel", "driver_id": "7",
                        "tenant_id": "7"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(CashHandInError) as cm:
                    resolve_handin(5, **kwargs)
                self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(CashHandInError) as cm:
            resolve_handin("5", action="reject")
        self.assertEqual(cm.exception.code, "not_found")
        # Unknown action still judged first (pinned lane).
        with self.assertRaises(CashHandInError) as cm:
            resolve_handin(5, action="confirm")
        self.assertEqual(cm.exception.code, "bad_action")
