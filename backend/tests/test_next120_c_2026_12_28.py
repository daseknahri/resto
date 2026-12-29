"""Kepoli next120 Track C: driver/payout/P1.

Recorded lead (next119 C residual) verified on base: the
hand-in actor_role value judged (next111: respelled/garbage
role refused, exact/padded/empty pinned), but the manual-
assign actor_role lane still judged type/length only -- a
respelled "Owner"/"ADMIN" or garbage "staff" role stored
verbatim in manually_assigned_by_role, the audit identity
no sibling door recognises. The only prod callers pass
exact "admin"/"owner"; any other non-empty role now
refuses bad_actor_role before any lookup, and a control
character in the service override_reason (view doors
judged next89) refuses bad_override_reason instead of
storing verbatim. Exact/padded/empty roles and plain
override text keep their pinned lanes. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next120CManualAssignActorRoleTests(TransactionTestCase):
    def test_respelled_or_garbage_role_refused_before_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for bad in ("Owner", "OWNER", "Admin", "ADMIN",
                    "ownerr", "staff", "driver", "owner1",
                    "own\ner", "own\x80er", " owner x"):
            with self.subTest(role=repr(bad)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role=bad)
                self.assertEqual(cm.exception.code,
                                 "bad_actor_role")

    def test_exact_and_absent_roles_still_reach_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for role in ("owner", "admin", " owner ", " admin ",
                     "", None):
            with self.subTest(role=repr(role)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role=role)
                self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(DeliveryActionError) as cm:
            manual_assign_delivery_job(5, 6)
        self.assertEqual(cm.exception.code, "not_found")


class Next120CManualAssignOverrideReasonTests(TransactionTestCase):
    def test_control_override_reason_refused_before_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for bad in ("known\ndriver", "known\x00driver",
                    "known\x7fdriver", "known\x80driver",
                    "known\x9fdriver", "known\x85driver"):
            with self.subTest(reason=repr(bad)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role="admin",
                        override_reason=bad)
                self.assertEqual(cm.exception.code,
                                 "bad_override_reason")

    def test_plain_override_reason_still_reaches_lookup(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        for good in ("known driver, called him",
                     "السائق معروف", "", None):
            with self.subTest(reason=repr(good)):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role="admin",
                        override_reason=good)
                self.assertEqual(cm.exception.code, "not_found")
