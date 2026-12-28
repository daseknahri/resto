"""Kepoli next84 Track A: profile settings boolean strictness.

Fresh (next83 A residual): sales/HappyHour booleans require a real
boolean, but ProfileSerializer's writable model booleans -- the
owner settings / settings-import surface (delivery, COD, publish,
open, auto-accept, ...) -- went through DRF BooleanField coercion,
so "false"/"true"/0/1/"0"/"1" respelled the toggle (a settings
import could silently publish/close/enable COD on a string never
typed as a boolean). Real booleans only now; absent (partial
PATCH) unchanged. Wallet OFF.
"""
from django.test import SimpleTestCase

from tenancy.serializers import ProfileSerializer

FIELDS = (
    "delivery_enabled", "account_required_pickup_delivery",
    "cod_enabled", "guest_cod_enabled", "sms_notifications_enabled",
    "auto_confirm_reservations", "reservation_reminders_enabled",
    "directory_opt_in", "is_open", "is_menu_temporarily_disabled",
    "is_menu_published", "auto_reset_availability",
    "winback_enabled", "referral_enabled", "auto_accept_orders",
)
BAD = ("false", "true", "False", "True", "0", "1", 0, 1)


class Next84ATests(SimpleTestCase):
    def test_profile_booleans_refuse_respelled(self):
        for field in FIELDS:
            for value in BAD:
                with self.subTest(field=field, value=repr(value)):
                    s = ProfileSerializer(
                        data={field: value}, partial=True)
                    self.assertFalse(s.is_valid())
                    self.assertIn(field, s.errors)

    def test_real_booleans_and_absent_still_pass(self):
        for field in FIELDS:
            with self.subTest(field=field):
                s = ProfileSerializer(
                    data={field: False}, partial=True)
                self.assertTrue(s.is_valid(), s.errors)
                self.assertIs(s.validated_data[field], False)
        for field in ("sms_notifications_enabled", "is_open", "cod_enabled"):
            with self.subTest(field=field, value=True):
                s = ProfileSerializer(
                    data={field: True}, partial=True)
                self.assertTrue(s.is_valid(), s.errors)
                self.assertIs(s.validated_data[field], True)
        s = ProfileSerializer(data={}, partial=True)
        self.assertTrue(s.is_valid(), s.errors)
