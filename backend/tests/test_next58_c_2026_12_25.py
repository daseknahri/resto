"""Kepoli next58 Track C: manual-assign / frozen actor+text bounds.

Fresh: manual_assign_delivery_job stored actor_user_id raw into
an IntegerField (float/True/huge crash or misattribute the audit
stamp), truncated actor_role at 12 and override_reason at 300;
its driver_id and resolve_frozen_job's driver_id had no bigint
bound (a >bigint id overflowed the pk lookup); frozen
food_transfer_note / fail reason truncated at 300, clipping the
human record the freeze exists to keep. Strict bounded actor,
real text refusing overlong, driver ids bigint-bounded -- all
refusing before any job lookup. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next58CTests(TransactionTestCase):
    def test_manual_assign_actor_role_override_driver_strict(self):
        from accounts.delivery_service import (
            DeliveryActionError, manual_assign_delivery_job)

        # No job 5 in the throwaway DB: a lookup-first lane would
        # answer not_found instead of the strictness code.
        for bad in (1.9, True, "٩", 2 ** 31, 0, -3, [9], "x"):
            with self.subTest(actor=str(bad)[:30]):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=bad, actor_role="owner")
                self.assertEqual(cm.exception.code, "bad_actor_user_id")
        for bad in (123, ["owner"], "x" * 13):
            with self.subTest(role=str(bad)[:30]):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(
                        5, 6, actor_user_id=9, actor_role=bad)
                self.assertEqual(cm.exception.code, "bad_actor_role")
        with self.assertRaises(DeliveryActionError) as cm:
            manual_assign_delivery_job(
                5, 6, actor_user_id=9, actor_role="owner",
                override_reason="x" * 301)
        self.assertEqual(cm.exception.code, "bad_override_reason")
        for bad in (2 ** 63, "9" * 30, 0, -3):
            with self.subTest(driver=str(bad)[:30]):
                with self.assertRaises(DeliveryActionError) as cm:
                    manual_assign_delivery_job(5, bad)
                self.assertEqual(cm.exception.code, "driver_required")
        # Clean audit fields still reach the lookup.
        with self.assertRaises(DeliveryActionError) as cm:
            manual_assign_delivery_job(
                5, 6, actor_user_id="9", actor_role="owner",
                override_reason="x" * 300)
        self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(DeliveryActionError) as cm:
            manual_assign_delivery_job(5, 6)
        self.assertEqual(cm.exception.code, "not_found")

    def test_frozen_note_reason_driver_actor_strict(self):
        from accounts.delivery_service import (
            FrozenResolutionError, resolve_frozen_job)

        with self.assertRaises(FrozenResolutionError) as cm:
            resolve_frozen_job(
                5, action="reassign", driver_id=6,
                food_transfer_note="x" * 301)
        self.assertEqual(cm.exception.code, "bad_food_transfer_note")
        with self.assertRaises(FrozenResolutionError) as cm:
            resolve_frozen_job(5, action="fail", reason="x" * 301)
        self.assertEqual(cm.exception.code, "bad_reason")
        for bad in (2 ** 63, "9" * 30, 0, -3):
            with self.subTest(driver=str(bad)[:30]):
                with self.assertRaises(FrozenResolutionError) as cm:
                    resolve_frozen_job(
                        5, action="reassign", driver_id=bad,
                        food_transfer_note="handed over")
                self.assertEqual(cm.exception.code, "driver_required")
        with self.assertRaises(FrozenResolutionError) as cm:
            resolve_frozen_job(
                5, action="fail", reason="spoiled", actor_user_id=1.9)
        self.assertEqual(cm.exception.code, "bad_actor_user_id")
        # Clean text/driver/actor still reach the lookup.
        with self.assertRaises(FrozenResolutionError) as cm:
            resolve_frozen_job(
                5, action="reassign", driver_id=6,
                food_transfer_note="x" * 300, actor_user_id=9)
        self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(FrozenResolutionError) as cm:
            resolve_frozen_job(5, action="fail", reason="x" * 300)
        self.assertEqual(cm.exception.code, "not_found")
