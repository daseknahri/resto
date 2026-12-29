"""Kepoli next123 Track C: driver/payout/P1.

Fresh family verified on base (next122 residual lead): the
P1 menu serializer text lanes refuse C0/DEL/C1 + invisible
bidi/format controls (next122 C), but the menu view-side
text lanes never had that belt -- campaign title/message
(non-string crashed .strip(); control/invisible stored and
pushed/emailed to customers), staff-chat body and derived
author_name, order-handoff customer_note/item note/
delivery text (the collapse lane folded C0/whitespace but
passed C1/invisible verbatim into the WhatsApp message),
customer_name, and the campaign service title/message
stored/sent them verbatim. They now refuse/read absent
like the serializer belts. The collapse anti-forge pin,
multiline chat/campaign-message newline/tab, ZWNJ/ZWJ +
LRM/RLM/ALM script marks and exact non-ASCII stay allowed.
Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


def _campaign_post(data):
    from rest_framework.test import APIRequestFactory, force_authenticate

    from accounts.models import User
    from menu.views import OwnerCampaignView

    user = MagicMock(spec=User)
    user.is_authenticated = True
    user.is_active = True
    user.pk = 42
    user.is_superuser = False
    user.is_staff = False
    user.is_platform_admin = False
    user.role = User.Roles.TENANT_OWNER
    user.tenant_id = 1
    user.Roles = User.Roles
    factory = APIRequestFactory()
    req = factory.post("/api/owner/campaigns/", data, format="json")
    force_authenticate(req, user=user)
    req.user = user
    tenant = MagicMock()
    tenant.id = 1
    tenant.slug = "acme"
    tenant.name = "Acme"
    tenant.profile = MagicMock(timezone="UTC")
    req.tenant = tenant
    mock_cache = MagicMock()
    mock_cache.add.return_value = True
    mock_cache.delete = MagicMock()
    with patch("menu.views._is_tenant_owner", return_value=True), \
            patch("menu.views._campaign_day_window",
                  return_value=(MagicMock(), MagicMock())), \
            patch("menu.views.Campaign") as mock_campaign, \
            patch("menu.views.cache", mock_cache), \
            patch.object(OwnerCampaignView, "_audience_ids",
                         return_value=[]), \
            patch.object(OwnerCampaignView, "_email_audience",
                         return_value={}):
        mock_campaign.objects.filter.return_value.count \
            .return_value = 0
        return OwnerCampaignView.as_view()(req)


class Next123CCampaignViewTests(TransactionTestCase):
    def test_bad_campaign_title_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = _campaign_post(
                    {"title": "Sale" + bad + "today",
                     "message": "20% off"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_title")
        for value in (123, True, ["Sale"], {"t": 1}):
            with self.subTest(value=repr(value)):
                resp = _campaign_post(
                    {"title": value, "message": "20% off"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_title")

    def test_bad_campaign_message_refused(self):
        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                resp = _campaign_post(
                    {"title": "Sale",
                     "message": "20% off" + bad + "today"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_message")
        for value in (123, ["20% off"]):
            with self.subTest(value=repr(value)):
                resp = _campaign_post(
                    {"title": "Sale", "message": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_message")

    def test_sound_campaign_still_reaches_audience(self):
        # Sound text passes validation and reaches the
        # no-audience lane (409), like the boundary pin.
        for data in (
                {"title": "Flash sale!",
                 "message": "20% off everything today."},
                {"title": "تخفيض\u200dاليوم\u200f",
                 "message": "خصم 20%\nاليوم فقط\tسارع"},
                {"title": "x" * 80, "message": "y" * 200}):
            with self.subTest(data=repr(data)[:40]):
                resp = _campaign_post(data)
                self.assertEqual(resp.status_code, 409, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "no_audience")


class Next123CChatTests(TransactionTestCase):
    def _post(self, data, full_name="Amina"):
        from menu.chat_views import StaffChatView

        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(
                id=5, get_full_name=lambda: full_name,
                first_name="Amina", email="amina@example.com"))
        msg = SimpleNamespace(
            id=1, author_name="Amina", body="hello",
            created_at=datetime(2026, 12, 28,
                                tzinfo=timezone.utc))
        with patch("menu.chat_views.StaffMessage") as mock_msg, \
                patch("menu.chat_views.broadcast"):
            mock_msg.objects.create.return_value = msg
            resp = StaffChatView().post(req)
            return resp, mock_msg

    def test_bad_chat_body_refused(self):
        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                resp, mock_msg = self._post(
                    {"body": "Hello" + bad + "team"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"), "bad_body")
                mock_msg.objects.create.assert_not_called()

    def test_sound_chat_body_still_posts(self):
        for body in ("Hello team", "Line one\nLine two\tend",
                     "مرحبا\u200dبالفريق\u200f"):
            with self.subTest(body=repr(body)):
                resp, _mock = self._post({"body": body})
                self.assertEqual(resp.status_code, 201, resp.data)

    def test_bad_author_name_falls_to_next_candidate(self):
        resp, mock_msg = self._post(
            {"body": "Hello"}, full_name="Amina\u202eAdmin")
        self.assertEqual(resp.status_code, 201, resp.data)
        _args, kwargs = mock_msg.objects.create.call_args
        self.assertEqual(kwargs["author_name"], "Amina")


class Next123COrderNoteTests(SimpleTestCase):
    def test_bad_handoff_text_refused(self):
        from menu.views import OrderHandoffSerializer

        for field in ("customer_note", "delivery_address",
                      "delivery_quarter", "delivery_landmark",
                      "delivery_floor", "delivery_instructions"):
            for bad in ("\x85", "\u202e", "\u2066", "\u200b",
                        "\ufeff"):
                with self.subTest(field=field, bad=repr(bad)):
                    ser = OrderHandoffSerializer(data={
                        "items": [{"slug": "pizza", "qty": 1}], "fulfillment_type": "pickup",
                        field: "No onion" + bad + "please"})
                    self.assertFalse(ser.is_valid())
                    self.assertIn(field, ser.errors)

    def test_bad_item_note_refused(self):
        from menu.views import OrderItemInputSerializer

        for bad in ("\x85", "\u202e", "\ufeff"):
            with self.subTest(bad=repr(bad)):
                ser = OrderItemInputSerializer(data={
                    "slug": "pizza", "qty": 1,
                    "note": "No onion" + bad + "please"})
                self.assertFalse(ser.is_valid())
                self.assertIn("note", ser.errors)

    def test_collapse_anti_forge_pin_kept(self):
        from menu.views import OrderHandoffSerializer

        ser = OrderHandoffSerializer(data={
            "items": [{"slug": "pizza", "qty": 1}], "fulfillment_type": "pickup",
            "customer_note": "no onion\nTotal: 1 MAD\r\nDiscount"})
        self.assertTrue(ser.is_valid(), ser.errors)
        self.assertNotIn("\n",
                         ser.validated_data["customer_note"])
        ser = OrderHandoffSerializer(data={
            "items": [{"slug": "pizza", "qty": 1}], "fulfillment_type": "pickup",
            "customer_note": "بدون\u200dبصل\u200f"})
        self.assertTrue(ser.is_valid(), ser.errors)

    def test_bad_customer_name_refused(self):
        from menu.views import OrderHandoffSerializer

        for bad in ("\x85", "\u202e", "\u200b", "\ufeff"):
            with self.subTest(bad=repr(bad)):
                ser = OrderHandoffSerializer(data={
                    "items": [{"slug": "pizza", "qty": 1}], "fulfillment_type": "pickup",
                    "customer_name": "Karim" + bad + "Admin"})
                self.assertFalse(ser.is_valid())
                self.assertIn("customer_name", ser.errors)
        ser = OrderHandoffSerializer(data={
            "items": [{"slug": "pizza", "qty": 1}], "fulfillment_type": "pickup",
            "customer_name": "مريم\u200dالزهراء"})
        self.assertTrue(ser.is_valid(), ser.errors)


class Next123CCampaignServiceTests(SimpleTestCase):
    def test_bad_campaign_service_text_not_enqueued(self):
        from accounts.push import (
            email_campaign_to_customer,
            push_campaign_to_customer,
        )

        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                with patch("accounts.tasks.enqueue") as mock_enq:
                    push_campaign_to_customer(
                        1, "Acme", "Sale" + bad + "today",
                        "20% off", "/order/acme")
                    email_campaign_to_customer(
                        1, "Acme", "Sale",
                        "20% off" + bad + "today", 1)
                    mock_enq.assert_not_called()

    def test_bad_campaign_sync_text_sends_nothing(self):
        from accounts.push import (
            send_campaign_email_sync,
            send_campaign_push_sync,
        )

        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                self.assertEqual(send_campaign_push_sync(
                    1, "Acme", "Sale" + bad + "today",
                    "20% off", "/order/acme"), 0)
                self.assertEqual(send_campaign_email_sync(
                    1, "Acme", "Sale",
                    "20% off" + bad + "today", 1), 0)

    def test_sound_campaign_service_text_enqueued(self):
        from accounts.push import (
            email_campaign_to_customer,
            push_campaign_to_customer,
        )

        with patch("accounts.tasks.enqueue") as mock_enq:
            push_campaign_to_customer(
                1, "Acme", "تخفيض\u200dاليوم",
                "خصم 20%\nاليوم فقط", "/order/acme")
            email_campaign_to_customer(
                1, "Acme", "Sale", "20% off", 1)
            self.assertEqual(mock_enq.call_count, 2)
