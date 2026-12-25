"""Heavy50 C store (25 Dec 2026): fresh store gaps off heavy49-integrate.

Proven gaps on 41268ec1:
- Owner campaign broadcast (push+email to past customers) title/message
  never judged: "Doliprane -20% today" advertised a medicine online.
  Same for the winback custom message (push+email body).
- Owner rating reply never judged: "Doliprane back in stock, order
  online" saved and shipped to the customer (order status/account);
  legacy replies shipped too.
- Marketplace menu still shipped stock_on_confirmation (owner
  stock-timing ops state) after heavy47 C nulled it on the direct
  catalogue. Parapharmacy broadcasts/replies must keep passing.
"""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BACKEND = Path(__file__).resolve().parent.parent


def _src(rel):
    return (BACKEND / rel).read_text(encoding="utf-8")


class BroadcastMedicineTests(SimpleTestCase):
    def test_medicine_broadcast_title_message_block(self):
        from menu.pharmacy_guard import broadcast_block_reason
        for title, message in (
            ("Doliprane -20%", "Today only"),
            ("Promo sante", "paracetamol offert ce week-end"),
            ("Soldes", "Amoxicilline en stock, commandez en ligne"),
        ):
            self.assertEqual(
                broadcast_block_reason(title, message),
                "medicine_not_sold_online", (title, message))

    def test_parapharmacy_broadcast_passes(self):
        from menu.pharmacy_guard import broadcast_block_reason
        self.assertIsNone(broadcast_block_reason(
            "Parapharmacie -20%", "Soins hydratants en promo"))
        self.assertIsNone(broadcast_block_reason(
            "Soldes hiver", "Jusqu'a -30% sur les soins"))

    def test_safe_broadcast_text_falls_back_on_medicine(self):
        from menu.pharmacy_guard import safe_broadcast_text
        fallback = "Come back and order from Shop."
        self.assertEqual(
            safe_broadcast_text("Doliprane -20% pour vous", fallback),
            fallback)
        self.assertEqual(safe_broadcast_text("", fallback), fallback)
        self.assertEqual(
            safe_broadcast_text("Parapharmacie -20%", fallback),
            "Parapharmacie -20%")

    def test_winback_send_uses_safe_broadcast_text(self):
        src = _src("menu/management/commands/send_winback_nudges.py")
        self.assertIn("safe_broadcast_text", src)


class CampaignViewMedicineTests(SimpleTestCase):
    def _post(self, title, message):
        from menu.views import OwnerCampaignView
        view = OwnerCampaignView()
        request = SimpleNamespace(
            data={"title": title, "message": message},
            tenant=SimpleNamespace(
                id=7, schema_name="shop", name="Shop", slug="shop"),
            user=SimpleNamespace(pk=3))
        campaign = MagicMock()
        campaign.objects.filter.return_value.count.return_value = 0
        row = SimpleNamespace(
            id=1, title=title, message=message, created_by_user_id=3,
            audience_count=1, sent_count=1,
            created_at=MagicMock())
        row.created_at.isoformat.return_value = "2026-12-25T00:00:00+00:00"
        campaign.objects.create.return_value = row
        with patch("menu.views.Campaign", campaign), \
                patch("menu.views.cache") as cache, \
                patch.object(OwnerCampaignView, "_audience_ids",
                             return_value=[11]), \
                patch.object(OwnerCampaignView, "_email_audience",
                             return_value={}), \
                patch("accounts.push.push_campaign_to_customer") as push, \
                patch("accounts.push.email_campaign_to_customer"), \
                patch("accounts.notifications.record_notification"):
            cache.add.return_value = True
            resp = view.post(request)
        return resp, campaign, push

    def test_medicine_campaign_refused_not_sent(self):
        resp, campaign, push = self._post(
            "Doliprane -20%", "Commandez en ligne")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "medicine_not_sold_online")
        campaign.objects.create.assert_not_called()
        push.assert_not_called()

    def test_parapharmacy_campaign_still_sends(self):
        resp, campaign, push = self._post(
            "Parapharmacie -20%", "Soins hydratants")
        self.assertEqual(resp.status_code, 201)
        campaign.objects.create.assert_called_once()
        push.assert_called_once()


class OwnerReplyMedicineTests(SimpleTestCase):
    def test_public_owner_reply_scrubs_medicine(self):
        from menu.pharmacy_guard import public_owner_reply
        self.assertEqual(
            public_owner_reply("Doliprane back in stock, order online"),
            "")
        self.assertEqual(
            public_owner_reply("Merci ! La parapharmacie est ouverte."),
            "Merci ! La parapharmacie est ouverte.")
        self.assertEqual(public_owner_reply(""), "")
        self.assertEqual(public_owner_reply(None), "")

    def test_customer_emitters_scrub_owner_reply(self):
        self.assertIn("public_owner_reply", _src("menu/views.py"))
        self.assertIn("public_owner_reply", _src("accounts/views.py"))

    def _reply(self, text):
        from menu.views import OwnerRatingReplyView
        view = OwnerRatingReplyView()
        rating = MagicMock()
        rating.owner_reply = ""
        rating.owner_reply_at = None
        request = SimpleNamespace(data={"reply": text})
        with patch.object(OwnerRatingReplyView, "_get_rating",
                          return_value=(rating, None)):
            resp = view.post(request, pk=1)
        return resp, rating

    def test_medicine_owner_reply_refused_not_saved(self):
        resp, rating = self._reply(
            "Doliprane de retour, commandez en ligne")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.data["code"], "medicine_not_sold_online")
        rating.save.assert_not_called()

    def test_parapharmacy_owner_reply_still_saves(self):
        resp, rating = self._reply("Merci, a bientot en parapharmacie !")
        self.assertEqual(resp.status_code, 200)
        rating.save.assert_called_once()


class MarketplaceStockTimingLeakTests(SimpleTestCase):
    def test_marketplace_menu_hides_stock_on_confirmation(self):
        src = _src("accounts/views.py")
        self.assertIn('"stock_on_confirmation": False', src)
        self.assertNotIn(
            '"stock_on_confirmation": bool(\n'
            '                                getattr(dish, '
            '"stock_on_confirmation"', src)
