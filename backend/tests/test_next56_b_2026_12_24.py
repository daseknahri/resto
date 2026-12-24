"""Kepoli next56 Track B: sales bulk/reminder id strictness.

Carried (next55 B residual): the sales bulk ``ids`` serializers
had no bigint bound, so a >2**63-1 id reached ``id__in`` and
overflowed Postgres as a 500 instead of a 400. The reminder
result serializers (reminder_id / lead_id) share the lane.
Garbage ids refuse at the serializer; clean ids still pass and
bulk dedupe is preserved. Wallet OFF.
"""
from django.test import TransactionTestCase

AR1 = "\u0661"
HUGE = 2 ** 63


class Next56BTests(TransactionTestCase):
    def test_bulk_ids_bigint_bound(self):
        from sales.serializers import (
            OwnerReservationBulkReminderSerializer,
            OwnerReservationBulkUpdateSerializer,
        )

        for cls, extra in (
                (OwnerReservationBulkUpdateSerializer,
                 {"status": "contacted"}),
                (OwnerReservationBulkReminderSerializer, {})):
            for bad_ids in ([HUGE], [1, HUGE], ["9" * 30], [AR1],
                            [1.9], [True], [0], [-1]):
                with self.subTest(cls=cls.__name__, ids=str(bad_ids)):
                    s = cls(data={"ids": bad_ids, **extra})
                    self.assertFalse(s.is_valid(), s.validated_data)
            good = cls(data={"ids": [1, "2", 1], **extra})
            self.assertTrue(good.is_valid(), good.errors)
            self.assertEqual(good.validated_data["ids"], [1, 2])

    def test_reminder_result_ids_bigint_bound(self):
        from sales.serializers import (
            OwnerReservationBulkReminderResultSerializer,
            ReservationReminderResultSerializer,
        )

        for bad in (HUGE, "9" * 30, AR1, 1.9, True, 0, -1):
            with self.subTest(reminder_id=str(bad)):
                s = ReservationReminderResultSerializer(
                    data={"reminder_id": bad, "status": "opened"})
                self.assertFalse(s.is_valid(), s.validated_data)
                bulk = OwnerReservationBulkReminderResultSerializer(
                    data={"items": [{"lead_id": bad, "reminder_id": 1,
                                     "status": "opened"}]})
                self.assertFalse(bulk.is_valid(), bulk.validated_data)
                bulk2 = OwnerReservationBulkReminderResultSerializer(
                    data={"items": [{"lead_id": 1, "reminder_id": bad,
                                     "status": "opened"}]})
                self.assertFalse(bulk2.is_valid(), bulk2.validated_data)
        good = ReservationReminderResultSerializer(
            data={"reminder_id": 1, "status": "opened"})
        self.assertTrue(good.is_valid(), good.errors)
