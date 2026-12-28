"""Kepoli next111 Track C: driver/payout/P1.

Fresh sibling verified on base: confirm_handin strips
actor_role (next59 padded-owner belt) but never judged its
value -- a respelled "Owner"/"ADMIN" or garbage "staff"
role missed the == "owner" owner-kept-cash check, so the
partner wallet topped up on cash the restaurant already
kept (the double-pay shape next59 closed for padding).
The only prod callers pass exact "admin"/"owner"; any other
non-empty role now refuses bad_actor_role before any
lookup. Empty/None and padded exact roles keep their
pinned lanes. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next111CConfirmHandinActorRoleTests(TransactionTestCase):
    def test_respelled_or_garbage_role_refused_before_lookup(self):
        from accounts.cash_service import (
            CashHandInError, confirm_handin)

        for bad in ("Owner", "OWNER", "Admin", "ADMIN",
                    "ownerr", "staff", "driver", "owner1",
                    "own\ner", " owner x"):
            with self.subTest(role=repr(bad)):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(5, actor_user_id=9,
                                   actor_role=bad)
                self.assertEqual(cm.exception.code,
                                 "bad_actor_role")

    def test_exact_and_absent_roles_still_reach_lookup(self):
        from accounts.cash_service import (
            CashHandInError, confirm_handin)

        for role in ("owner", "admin", " owner ", " admin ",
                     "", None):
            with self.subTest(role=repr(role)):
                with self.assertRaises(CashHandInError) as cm:
                    confirm_handin(5, actor_user_id=9,
                                   actor_role=role)
                self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(CashHandInError) as cm:
            confirm_handin(5)
        self.assertEqual(cm.exception.code, "not_found")
