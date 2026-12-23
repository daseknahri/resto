"""Heavy27-D security proof: plaintext bearers hashed + rotation-on-resend,
analytics session_id hashed, short handover codes 4->6 digits.

Red-first: on heavy26 base these fail (raw cancel/track tokens at rest,
raw analytics session_id, 4-digit codes, no share-rotate endpoint).
"""
import hashlib
import inspect
import uuid

from django.test import SimpleTestCase


def _field_names(model):
    return {f.name for f in model._meta.fields}


class LeadCancelTokenHashTests(SimpleTestCase):
    def test_only_hash_stored(self):
        from sales.models import Lead

        names = _field_names(Lead)
        self.assertIn("cancel_token_hash", names)
        self.assertNotIn("cancel_token", names)
        lead = Lead(name="Guest")
        raw = str(uuid.uuid4())
        lead.cancel_token = raw
        self.assertEqual(lead.cancel_token, raw)  # transient, for the email
        self.assertEqual(
            lead.cancel_token_hash, hashlib.sha256(raw.encode()).hexdigest()
        )
        self.assertNotEqual(lead.cancel_token_hash, raw)
        # A row re-fetched from DB has no raw token to leak/re-show.
        fresh = Lead(name="Guest", cancel_token_hash=lead.cancel_token_hash)
        self.assertEqual(fresh.cancel_token, "")

    def test_issue_rotates_and_revokes_previous(self):
        from sales.models import Lead

        lead = Lead(name="Guest")
        first = lead.issue_cancel_token()
        first_hash = lead.cancel_token_hash
        second = lead.issue_cancel_token()
        self.assertNotEqual(first, second)
        self.assertNotEqual(first_hash, lead.cancel_token_hash)
        self.assertEqual(Lead.hash_cancel_token(second), lead.cancel_token_hash)
        # uuid shape preserved: existing <uuid:token> URL + emailed links work.
        uuid.UUID(second)

    def test_blank_clears_hash(self):
        from sales.models import Lead

        lead = Lead(name="Guest")
        lead.issue_cancel_token()
        lead.cancel_token = None
        self.assertIsNone(lead.cancel_token_hash)


class RideTrackTokenHashTests(SimpleTestCase):
    def test_only_hash_stored(self):
        from accounts.models import RideRequest

        names = _field_names(RideRequest)
        self.assertIn("recipient_track_token_hash", names)
        self.assertNotIn("recipient_track_token", names)
        ride = RideRequest()
        ride.recipient_track_token = "raw-track-token-value-1234567890"
        self.assertEqual(ride.recipient_track_token, "raw-track-token-value-1234567890")
        self.assertEqual(
            ride.recipient_track_token_hash,
            hashlib.sha256(b"raw-track-token-value-1234567890").hexdigest(),
        )
        fresh = RideRequest(recipient_track_token_hash=ride.recipient_track_token_hash)
        self.assertEqual(fresh.recipient_track_token, "")

    def test_rotate_revokes_previous(self):
        from accounts.models import RideRequest

        ride = RideRequest()
        first = ride.rotate_recipient_track_token(save=False)
        first_hash = ride.recipient_track_token_hash
        second = ride.rotate_recipient_track_token(save=False)
        self.assertGreaterEqual(len(first), 40)
        self.assertNotEqual(first, second)
        self.assertNotEqual(first_hash, ride.recipient_track_token_hash)
        self.assertEqual(
            RideRequest.hash_recipient_track_token(second),
            ride.recipient_track_token_hash,
        )


class LookupAndResendRotationTests(SimpleTestCase):
    def test_public_manage_lookup_hashes_presented_token(self):
        from sales import views

        src = inspect.getsource(views.PublicReservationManageView)
        self.assertIn("cancel_token_hash", src)
        self.assertNotIn("cancel_token=", src.replace("cancel_token_hash=", ""))

    def test_owner_confirm_resend_rotates(self):
        from sales import views, messaging

        # Single confirm + bulk async wrapper both rotate before emailing,
        # so the previously emailed link is revoked on resend.
        self.assertIn("issue_cancel_token", inspect.getsource(views.OwnerReservationDetailView))
        self.assertIn("issue_cancel_token", inspect.getsource(messaging.send_reservation_confirmed_email_by_ids))

    def test_recipient_track_lookup_hashes(self):
        from accounts import ride_views

        src = inspect.getsource(ride_views.RecipientTrackView)
        self.assertIn("recipient_track_token_hash", src)

    def test_track_sms_rotates_on_every_send(self):
        from accounts import push

        src = inspect.getsource(push.send_recipient_track_sms_sync)
        self.assertIn("rotate_recipient_track_token", src)

    def test_share_rotate_endpoint_exists_and_is_rider_scoped(self):
        from accounts import ride_views

        view = ride_views.RideTrackLinkView
        src = inspect.getsource(view)
        self.assertIn("rotate_recipient_track_token", src)
        self.assertIn("rider=rider", src)


class AnalyticsSessionHashTests(SimpleTestCase):
    def test_session_id_hashed_at_ingest(self):
        from menu.views import AnalyticsEventInputSerializer

        s = AnalyticsEventInputSerializer()
        out = s.validate_session_id("abc123-def456")
        self.assertEqual(out, hashlib.sha256(b"abc123-def456").hexdigest())
        self.assertEqual(len(out), 64)
        # Deterministic: distinct-session counts preserved.
        self.assertEqual(out, s.validate_session_id("abc123-def456"))
        self.assertNotEqual(out, s.validate_session_id("abc123-def457"))

    def test_blank_and_pii_session_stay_blank(self):
        from menu.views import AnalyticsEventInputSerializer

        s = AnalyticsEventInputSerializer()
        self.assertEqual(s.validate_session_id(""), "")
        self.assertEqual(s.validate_session_id("guest@example.com"), "")


class ShortCodeEntropyTests(SimpleTestCase):
    def test_delivery_code_six_digits(self):
        from menu.views import _generate_delivery_code

        for _ in range(50):
            code = _generate_delivery_code()
            self.assertEqual(len(code), 6)
            self.assertTrue(code.isdigit())

    def test_pickup_code_six_digits_and_field_fits(self):
        from accounts.delivery_config import generate_pickup_handover_code
        from accounts.models import DeliveryJob

        for _ in range(50):
            code = generate_pickup_handover_code()
            self.assertEqual(len(code), 6)
            self.assertTrue(code.isdigit())
        field = DeliveryJob._meta.get_field("pickup_handover_code")
        self.assertGreaterEqual(field.max_length, 6)
