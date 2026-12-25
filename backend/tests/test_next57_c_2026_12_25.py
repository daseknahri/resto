"""Kepoli next57 Track C: delivery-job entry ids / text bounds.

Fresh: resolve_frozen_job / release_delivery_job /
manual_assign_delivery_job / log_contact_attempt filtered on the
raw job_id (and release/log on the raw driver_id) -- a float
truncated onto another job, True read as job 1, an Arabic-Indic
digit string mapped, a huge id overflowed. The driver_id lane was
strict in frozen/manual (next33/next34); the job_id lane never
was. Release reason crashed on non-string and truncated at 300;
the contact-attempt idempotency key crashed on non-string and
truncated at 120, so two keys differing past 120 collided.
Strict bigint ids (ASCII digit strings canonicalise), text
refuses overlong. Wallet OFF.
"""
from django.test import TransactionTestCase


class Next57CTests(TransactionTestCase):
    def test_job_entry_ids_strict(self):
        from accounts.delivery_service import (
            DeliveryActionError,
            FrozenResolutionError,
            log_contact_attempt,
            manual_assign_delivery_job,
            release_delivery_job,
            resolve_frozen_job,
        )

        bad_ids = [1.9, True, "١", 2 ** 63, 0, -3, [1], {"x": 1}, None]
        for bad in bad_ids:
            with self.subTest(job_id=str(bad)[:30]):
                with self.assertRaises(FrozenResolutionError) as cm:
                    resolve_frozen_job(bad, action="fail", reason="x")
                self.assertEqual(cm.exception.code, "bad_job_id")
                for fn in (lambda: release_delivery_job(bad, 5),
                           lambda: manual_assign_delivery_job(bad, 5),
                           lambda: log_contact_attempt(
                               bad, 5, channel="call")):
                    with self.assertRaises(DeliveryActionError) as cm:
                        fn()
                    self.assertEqual(cm.exception.code, "bad_job_id")
        for bad in bad_ids:
            with self.subTest(driver_id=str(bad)[:30]):
                for fn in (lambda: release_delivery_job(5, bad),
                           lambda: log_contact_attempt(
                               5, bad, channel="call")):
                    with self.assertRaises(DeliveryActionError) as cm:
                        fn()
                    self.assertEqual(cm.exception.code, "bad_driver_id")

    def test_release_reason_and_contact_key_strict_text(self):
        from accounts.delivery_service import (
            DeliveryActionError,
            log_contact_attempt,
            release_delivery_job,
        )

        # Garbage text refuses before any job lookup (no such job 5
        # in the throwaway DB, so a lookup-first lane would 404
        # with not_found instead of the text code).
        for bad in (123, ["x"], "x" * 301):
            with self.subTest(reason=str(bad)[:30]):
                with self.assertRaises(DeliveryActionError) as cm:
                    release_delivery_job(5, 6, reason=bad)
                self.assertEqual(cm.exception.code, "bad_reason")
        for bad in (123, ["x"], "x" * 121):
            with self.subTest(key=str(bad)[:30]):
                with self.assertRaises(DeliveryActionError) as cm:
                    log_contact_attempt(5, 6, channel="call",
                                        idempotency_key=bad)
                self.assertEqual(cm.exception.code, "bad_idempotency_key")
        # Clean text still reaches the lookup (not_found).
        with self.assertRaises(DeliveryActionError) as cm:
            release_delivery_job(5, 6, reason="x" * 300)
        self.assertEqual(cm.exception.code, "not_found")
        with self.assertRaises(DeliveryActionError) as cm:
            log_contact_attempt(5, 6, channel="call",
                                idempotency_key="x" * 120)
        self.assertEqual(cm.exception.code, "not_found")
