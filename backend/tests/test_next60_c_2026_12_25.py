"""Kepoli next60 Track C: initiate_handin strictness.

Fresh (next59 C residual): confirm_handin got strict actor/id
bounds, initiate_handin did not -- driver_id filtered raw
(True -> driver 1, float/huge overflow, >4300-digit crash in
int()), tenant_id int(str())-coerced "+5" / Arabic-Indic digits
onto tenant 5 and judged 0/negative/huge as real, note was
truncated at 200 (non-text crashed/sliced), and an overlong
idempotency_key truncated/collapsed at the view door. Strict
bounded ids + refuse-overlong note/key before any lookup; clean
fields still reach the lookup. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next60CTests(TransactionTestCase):
    def test_initiate_handin_ids_bounded(self):
        from accounts.cash_service import CashHandInError, initiate_handin

        for bad in (True, 1.9, 2 ** 63, 0, -3, "9" * 5000, [5],
                    None, "x", "+5", "٥"):
            with self.subTest(driver=str(bad)[:20]):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(bad, "10.00")
                self.assertEqual(cm.exception.code, "not_found")
        for bad in (True, 1.9, 2 ** 31, 0, -3, "9" * 5000, "+5",
                    "٥", "", [5]):
            with self.subTest(tenant=str(bad)[:20]):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(5, "10.00", tenant_id=bad)
                self.assertEqual(cm.exception.code, "bad_tenant")
        # Clean ids still reach the driver lookup (no driver 5).
        with self.assertRaises(CashHandInError) as cm:
            initiate_handin(5, "10.00", tenant_id=7)
        self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(CashHandInError) as cm:
            initiate_handin("5", "10.00", tenant_id="7")
        self.assertEqual(cm.exception.code, "not_found")

    def test_initiate_handin_note_and_key_refuse_overlong(self):
        from accounts.cash_service import CashHandInError, initiate_handin

        for kwargs, code in (
                ({"note": "x" * 201}, "bad_note"),
                ({"note": 123}, "bad_note"),
                ({"note": ["x"]}, "bad_note"),
                ({"idempotency_key": "k" * 121},
                 "bad_idempotency_key"),
                ({"idempotency_key": 123}, "bad_idempotency_key"),
                ({"idempotency_key": ["k"]}, "bad_idempotency_key")):
            with self.subTest(kwargs=str(kwargs)[:30]):
                with self.assertRaises(CashHandInError) as cm:
                    initiate_handin(5, "10.00", **kwargs)
                self.assertEqual(cm.exception.code, code)
        # At-bound note/key still reach the driver lookup.
        with self.assertRaises(CashHandInError) as cm:
            initiate_handin(5, "10.00", note="x" * 200,
                            idempotency_key="k" * 120)
        self.assertEqual(cm.exception.code, "not_found")
