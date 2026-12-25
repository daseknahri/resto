"""Kepoli next59 Track C: confirm_handin actor/id strictness.

Fresh (next58 C residual): confirm_handin stored actor_user_id
raw into an IntegerField and truncated actor_role at 12; a
padded " owner" role missed the == "owner" owner-kept-cash
check, so the partner wallet topped up on cash the restaurant
already kept (double-pay shape); a non-string role crashed.
handin_id / tenant_id filtered raw (float/True/huge overflow).
Strict bounded actor + ids, refusing before any lookup; clean
fields still reach the lookup. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next59CTests(TransactionTestCase):
    def test_confirm_handin_actor_strict(self):
        from accounts.cash_service import CashHandInError, confirm_handin

        for bad in (1.9, True, 2 ** 31, 0, -3, [9], "x", "9" * 5000):
            with self.subTest(actor=str(bad)[:30]):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(5, actor_user_id=bad, actor_role="owner")
                self.assertEqual(cm.exception.code, "bad_actor_user_id")
        for bad in (123, ["owner"], "x" * 13, "owner" + "x" * 8):
            with self.subTest(role=str(bad)[:30]):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(5, actor_user_id=9, actor_role=bad)
                self.assertEqual(cm.exception.code, "bad_actor_role")
        # Clean actor/role (incl. padded owner, normalised by the
        # strip) still reach the lookup: no hand-in 5 exists.
        with self.assertRaises(CashHandInError) as cm:
            confirm_handin(5, actor_user_id="9", actor_role=" owner ")
        self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(CashHandInError) as cm:
            confirm_handin(5)
        self.assertEqual(cm.exception.code, "not_found")

    def test_confirm_handin_ids_bounded(self):
        from accounts.cash_service import CashHandInError, confirm_handin

        for bad in (1.9, True, 2 ** 63, 0, -3, "9" * 5000, [5]):
            with self.subTest(handin=str(bad)[:30]):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(bad, actor_role="admin")
                self.assertEqual(cm.exception.code, "not_found")
        for bad in (1.9, True, 2 ** 63, "9" * 5000):
            with self.subTest(tenant=str(bad)[:30]):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(code="123456", tenant_id=bad,
                                   actor_role="owner")
                self.assertEqual(cm.exception.code, "not_found")
