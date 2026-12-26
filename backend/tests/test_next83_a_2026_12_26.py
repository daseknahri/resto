"""Kepoli next83 Track A: sales writable BooleanField strictness.

Fresh (next82 A residual): HappyHour is_active requires a real
boolean, but the two writable sales serializer booleans --
OwnerReservationBulkReminderSerializer.require_failed_last_reminder
and AdminPlanFeatureFlagItemSerializer.enabled -- went through DRF
BooleanField coercion, so "false"/"true"/0/1/"0"/"1" respelled the
flag (a bulk reminder could silently widen/narrow its audience, a
plan feature flag could flip on a string never typed as a boolean).
Real booleans only now; absent/default unchanged. Wallet OFF.
"""
from django.test import SimpleTestCase

from sales.serializers import (
    AdminPlanFeatureFlagItemSerializer,
    AdminPlanFeatureFlagUpdateSerializer,
    OwnerReservationBulkReminderSerializer,
)

BAD = ("false", "true", "False", "True", "0", "1", 0, 1, "yes", "no",
       [], [True], {})


class Next83ATests(SimpleTestCase):
    def test_bulk_reminder_flag_refuses_respelled(self):
        for value in BAD:
            with self.subTest(value=repr(value)):
                s = OwnerReservationBulkReminderSerializer(data={
                    "ids": [1],
                    "require_failed_last_reminder": value})
                self.assertFalse(s.is_valid())
                self.assertIn("require_failed_last_reminder", s.errors)

    def test_feature_flag_enabled_refuses_respelled(self):
        for value in BAD:
            with self.subTest(value=repr(value)):
                s = AdminPlanFeatureFlagItemSerializer(data={
                    "key": "checkout_payments", "enabled": value})
                self.assertFalse(s.is_valid())
                self.assertIn("enabled", s.errors)

    def test_feature_flag_nested_refuses_respelled(self):
        s = AdminPlanFeatureFlagUpdateSerializer(data={
            "feature_flags": [
                {"key": "checkout_payments", "enabled": "false"}]})
        self.assertFalse(s.is_valid())
        self.assertIn("feature_flags", s.errors)

    def test_real_booleans_and_absent_still_pass(self):
        for value in (True, False):
            with self.subTest(value=value):
                s = OwnerReservationBulkReminderSerializer(data={
                    "ids": [1],
                    "require_failed_last_reminder": value})
                self.assertTrue(s.is_valid(), s.errors)
                self.assertIs(
                    s.validated_data["require_failed_last_reminder"],
                    value)
                s = AdminPlanFeatureFlagItemSerializer(data={
                    "key": "checkout_payments", "enabled": value})
                self.assertTrue(s.is_valid(), s.errors)
                self.assertIs(s.validated_data["enabled"], value)
        s = OwnerReservationBulkReminderSerializer(data={"ids": [1]})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIs(
            s.validated_data["require_failed_last_reminder"], False)
