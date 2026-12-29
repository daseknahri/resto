"""Kepoli next123 Track A: billing/signup/settings-import.

Fresh family verified on base (next122 residual lead): the
sales serializer name/source/phone lanes refuse C0/DEL/C1 +
invisible bidi/format controls (next104/105), but the other
writable sales serializer text lanes never had that belt --
lead notes, reservation patch table_slug, timeline note,
reminder-result error, tenant-lifecycle reason, feature-flag
config text, tier-upgrade payment_reference/customer_note
and decision admin_note/payment_reference/invoice_currency
stored them verbatim (a U+202E reverses what follows in the
admin console / printed receipt while looking identical to
plain text; a NUL crashes the row create on Postgres).
They now refuse like the name lane. Multiline notes keep
their newline/tab lane; the reminder-error overlong
truncation pin, ZWNJ/ZWJ + LRM/RLM/ALM script marks and
exact non-ASCII stay allowed. Wallet OFF.
"""
from django.test import SimpleTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


class Next123ASalesSerializerTextBeltTests(SimpleTestCase):
    def _valid(self, cls, payload):
        ser = cls(data=payload)
        return ser.is_valid(), ser.errors

    def test_bad_lead_notes_refused(self):
        from sales.serializers import LeadSerializer

        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(LeadSerializer, {
                    "name": "Karim", "phone": "+212612345678",
                    "notes": "Call first" + bad + "then visit"})
                self.assertFalse(ok)
                self.assertIn("notes", errors)

    def test_bad_lead_email_refused(self):
        from sales.serializers import LeadSerializer

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(LeadSerializer, {
                    "name": "Karim",
                    "email": "karim" + bad + "@example.com"})
                self.assertFalse(ok)
                self.assertIn("email", errors)

    def test_sound_lead_still_valid(self):
        from sales.serializers import LeadSerializer

        for payload in (
                {"name": "Karim", "phone": "+212612345678",
                 "notes": "Line one\nLine two\tend"},
                {"name": "مريم\u200dالزهراء\u200f",
                 "email": "mariam@example.com",
                 "notes": "ملاحظة مهمة"},
                {"name": "Karim", "email": "karim@example.com",
                 "notes": ""}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(LeadSerializer, payload)
                self.assertTrue(ok, errors)

    def test_bad_table_slug_refused(self):
        from sales.serializers import OwnerReservationPatchSerializer

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(
                    OwnerReservationPatchSerializer,
                    {"table_slug": "table" + bad + "1"})
                self.assertFalse(ok)
                self.assertIn("table_slug", errors)

    def test_sound_table_slug_still_valid(self):
        from sales.serializers import OwnerReservationPatchSerializer

        for payload in ({"table_slug": "table-1"},
                        {"table_slug": ""},
                        {"table_slug": None},
                        {"table_slug": "  Table-2  "}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(
                    OwnerReservationPatchSerializer, payload)
                self.assertTrue(ok, errors)

    def test_bad_timeline_note_refused(self):
        from sales.serializers import (
            ReservationTimelineCreateSerializer)

        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(
                    ReservationTimelineCreateSerializer,
                    {"note": "Called" + bad + "no answer"})
                self.assertFalse(ok)
                self.assertIn("note", errors)
        ok, errors = self._valid(
            ReservationTimelineCreateSerializer,
            {"note": "Called\nNo answer\t retry"})
        self.assertTrue(ok, errors)

    def test_bad_reminder_error_refused(self):
        from sales.serializers import (
            OwnerReservationBulkReminderResultSerializer,
            ReservationReminderResultSerializer)

        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(
                    ReservationReminderResultSerializer,
                    {"reminder_id": 1, "status": "failed",
                     "error": "SMTP" + bad + "refused"})
                self.assertFalse(ok)
                self.assertIn("error", errors)
                ok, errors = self._valid(
                    OwnerReservationBulkReminderResultSerializer,
                    {"items": [{"lead_id": 1, "reminder_id": 2,
                                "status": "failed",
                                "error": "SMTP" + bad + "refused"}]})
                self.assertFalse(ok)
                self.assertIn("items", errors)

    def test_sound_reminder_error_still_valid(self):
        from sales.serializers import (
            ReservationReminderResultSerializer)

        # Overlong truncation pin (view truncates to 255) kept.
        for payload in (
                {"reminder_id": 1, "status": "failed",
                 "error": "x" * 400},
                {"reminder_id": 1, "status": "failed",
                 "error": "SMTP refused\nretry later"},
                {"reminder_id": 1, "status": "opened"}):
            with self.subTest(payload=repr(payload)[:40]):
                ok, errors = self._valid(
                    ReservationReminderResultSerializer, payload)
                self.assertTrue(ok, errors)

    def test_bad_lifecycle_reason_refused(self):
        from sales.serializers import TenantLifecycleUpdateSerializer

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                ok, errors = self._valid(
                    TenantLifecycleUpdateSerializer,
                    {"action": "cancel",
                     "reason": "Closed" + bad + "shop"})
                self.assertFalse(ok)
                self.assertIn("reason", errors)
        for payload in ({"action": "cancel",
                         "reason": "Closed shop"},
                        {"action": "suspend", "reason": ""},
                        {"action": "reactivate"}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(
                    TenantLifecycleUpdateSerializer, payload)
                self.assertTrue(ok, errors)

    def test_bad_feature_flag_config_text_refused(self):
        from sales.serializers import (
            AdminPlanFeatureFlagUpdateSerializer)

        # A real catalog key is needed for the sound lane; find
        # one from the catalog instead of hard-coding a name.
        from tenancy.tiering import plan_feature_flag_catalog

        key = plan_feature_flag_catalog()[0]["key"]
        for config in ({"label": "On\u202eoff"},
                       {"nested": ["ok", "bad\x00text"]},
                       [{"label": "bad\ufefftext"}],
                       {"bad\x1fkey": 1}):
            with self.subTest(config=repr(config)):
                ok, errors = self._valid(
                    AdminPlanFeatureFlagUpdateSerializer,
                    {"feature_flags": [
                        {"key": key, "enabled": True,
                         "config": config}]})
                self.assertFalse(ok)
                self.assertIn("feature_flags", errors)
        for config in ({"limit": 5, "label": "On"},
                       {"label": "مفعّل\u200d"}, None):
            with self.subTest(config=repr(config)):
                ok, errors = self._valid(
                    AdminPlanFeatureFlagUpdateSerializer,
                    {"feature_flags": [
                        {"key": key, "enabled": True,
                         "config": config}]})
                self.assertTrue(ok, errors)

    def test_bad_tier_upgrade_create_text_refused(self):
        from sales.serializers import (
            TierUpgradeRequestCreateSerializer)

        for field in ("payment_reference", "customer_note"):
            for bad in BAD_MULTI:
                with self.subTest(field=field, bad=repr(bad)):
                    # target_plan_code omitted on purpose: the
                    # field error must surface without a DB hit.
                    ok, errors = self._valid(
                        TierUpgradeRequestCreateSerializer,
                        {field: "Paid" + bad + "cash"})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)
        # payment_reference is single-line: newline refuses too.
        ok, errors = self._valid(
            TierUpgradeRequestCreateSerializer,
            {"payment_reference": "REF\n123"})
        self.assertFalse(ok)
        self.assertIn("payment_reference", errors)

    def test_bad_tier_upgrade_decision_text_refused(self):
        from sales.serializers import TierUpgradeDecisionSerializer

        for field in ("admin_note", "payment_reference",
                      "invoice_currency"):
            for bad in BAD_MULTI:
                with self.subTest(field=field, bad=repr(bad)):
                    base = "MAD" if field == "invoice_currency" \
                        else "Approved"
                    ok, errors = self._valid(
                        TierUpgradeDecisionSerializer,
                        {"decision": "approve",
                         field: base[:1] + bad + base[1:]})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)
        for field in ("payment_reference", "invoice_currency"):
            with self.subTest(field=field, bad="newline"):
                ok, errors = self._valid(
                    TierUpgradeDecisionSerializer,
                    {"decision": "approve",
                     field: "REF\n123" if field != "invoice_currency"
                     else "MA\nD"})
                self.assertFalse(ok)
                self.assertIn(field, errors)

    def test_sound_tier_upgrade_decision_still_valid(self):
        from sales.serializers import TierUpgradeDecisionSerializer

        for payload in (
                {"decision": "approve",
                 "admin_note": "Paid\nin full\tcash",
                 "payment_reference": "REF-123",
                 "invoice_currency": "MAD"},
                {"decision": "reject",
                 "admin_note": "رفض\u200dمؤقت\u200f"},
                {"decision": "approve"}):
            with self.subTest(payload=repr(payload)):
                ok, errors = self._valid(
                    TierUpgradeDecisionSerializer, payload)
                self.assertTrue(ok, errors)
