"""Kepoli next124 Track C: driver/payout/P1.

Fresh family verified on base (next123 residual lead): the
menu view campaign/chat/order-note text lanes refuse
C0/DEL/C1 + invisible bidi/format controls (next123 C),
but the rating/clock/payment/append-item note lanes only
judged type/length, and the rating-reply / customer-notes
lanes crashed .strip() on a non-string -- control/
invisible text stored verbatim into the rating, shift,
payment ledger, kitchen item note, owner reply and CRM
note (a U+202E reverses what follows; a NUL crashes the
row create on Postgres). They now refuse like the other
view belts. Multiline comment/reply/customer-notes keep
newline/tab; short notes stay single-line; ZWNJ/ZWJ +
LRM/RLM/ALM script marks, exact non-ASCII, absent/null
and empty-clear lanes unchanged. Wallet OFF.
"""
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff", "\n")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


def _req(data, user_id=5):
    return SimpleNamespace(
        data=data, user=SimpleNamespace(id=user_id),
        tenant=SimpleNamespace(id=1, slug="acme"))


class Next124CRatingCommentTests(SimpleTestCase):
    def _rate(self, data):
        from menu.views import rate_order_in_current_schema

        order = SimpleNamespace(status="completed")
        rating = SimpleNamespace(
            score=5, comment=data.get("comment", ""),
            created_at=datetime(2026, 12, 28,
                                tzinfo=timezone.utc))
        with patch("menu.views.Order") as mock_order, \
                patch("menu.views.Rating") as mock_rating, \
                patch("menu.views.IsOrderOwner") as mock_owner:
            mock_order.objects.get.return_value = order
            mock_order.Status.COMPLETED = "completed"
            mock_owner.return_value \
                .has_object_permission.return_value = True
            mock_rating.objects.create.return_value = rating
            resp = rate_order_in_current_schema(
                _req(data), "ORD-1")
            return resp, mock_rating

    def test_bad_rating_comment_refused(self):
        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                resp, mock_rating = self._rate(
                    {"score": 5,
                     "comment": "Great" + bad + "food"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_comment")
                mock_rating.objects.create.assert_not_called()

    def test_sound_rating_comment_still_posts(self):
        for comment in ("Great food",
                        "Line one\nLine two\tend",
                        "رائع\u200dجدا\u200f"):
            with self.subTest(comment=repr(comment)):
                resp, _mock = self._rate(
                    {"score": 5, "comment": comment})
                self.assertEqual(resp.status_code, 201, resp.data)


class Next124COwnerCustomerRatingNoteTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import OwnerCustomerRatingView

        order = SimpleNamespace(
            customer_id=7, handled_by_user_id=5,
            order_number="ORD-1")
        cr = SimpleNamespace(score=5, note=data.get("note", ""))
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._customer_has_order_at_staff_branch",
                      return_value=True), \
                patch("menu.views.Order") as mock_order, \
                patch("accounts.models.CustomerRating") as mock_cr:
            mock_order.objects.select_related.return_value \
                .filter.return_value.first.return_value = order
            mock_cr.objects.update_or_create.return_value = (
                cr, True)
            mock_cr.objects.filter.return_value.aggregate \
                .return_value = {"avg": 5.0, "cnt": 1}
            resp = OwnerCustomerRatingView().post(_req(data), 1)
            return resp, mock_cr

    def test_bad_rating_note_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp, mock_cr = self._post(
                    {"score": 5, "note": "Polite" + bad + "guest"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")
                mock_cr.objects.update_or_create \
                    .assert_not_called()

    def test_sound_rating_note_still_posts(self):
        resp, _mock = self._post(
            {"score": 5, "note": "مهذب\u200dجدا\u200f"})
        self.assertEqual(resp.status_code, 200, resp.data)


class Next124CClockPaymentNoteTests(SimpleTestCase):
    def test_bad_clock_note_refused(self):
        from menu.views import StaffClockInView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True):
                    resp = StaffClockInView().post(
                        _req({"note": "Early" + bad + "shift"}))
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")

    def test_sound_clock_note_still_posts(self):
        from menu.views import StaffClockInView

        shift = SimpleNamespace(
            id=1, user_id=5, user_name="Amina",
            clock_in=datetime(2026, 12, 28,
                              tzinfo=timezone.utc),
            clock_out=None, duration_hours=0,
            hourly_rate=None, note="Early shift")
        req = _req({"note": "مبكر\u200dاليوم\u200f"})
        req.user.get_full_name = lambda: "Amina"
        req.user.username = "amina"
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views.transaction"), \
                patch("menu.models.Shift") as mock_shift:
            mock_shift.objects.filter.return_value.exists \
                .return_value = False
            mock_shift.objects.create.return_value = shift
            resp = StaffClockInView().post(req)
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_bad_payment_note_refused(self):
        from menu.views import StaffOrderPaymentView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                with patch("menu.views._can_edit_tenant_order",
                           return_value=True), \
                        patch("menu.views._staff_clocked_in",
                              return_value=True):
                    resp = StaffOrderPaymentView().post(
                        _req({"method": "cash",
                              "note": "Cash" + bad + "held"}), 1)
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")

    def test_sound_payment_note_reaches_order(self):
        from menu.views import StaffOrderPaymentView

        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.transaction"), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.select_for_update.return_value \
                .prefetch_related.return_value.filter \
                .return_value.first.return_value = None
            resp = StaffOrderPaymentView().post(
                _req({"method": "cash",
                      "note": "نقدا\u200dاليوم\u200f"}), 1)
        self.assertEqual(resp.status_code, 404, resp.data)
        self.assertEqual(resp.data.get("code"), "not_found")


class Next124CAppendItemNoteTests(SimpleTestCase):
    def _post(self, note):
        from menu.views import StaffAppendOrderItemsView

        view = StaffAppendOrderItemsView()
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views._access_denied_response",
                      return_value=None), \
                patch("menu.views._pending_confirm_response",
                      return_value=None), \
                patch("menu.views.Order") as mock_order, \
                patch("menu.views.Dish") as mock_dish:
            order = SimpleNamespace(
                fulfillment_type=mock_order.FulfillmentType.TABLE,
                status=list(view._OPEN_STATUSES)[0],
                payment_status="unpaid")
            mock_order.objects.prefetch_related.return_value \
                .filter.return_value.first.return_value = order
            mock_dish.objects.filter.return_value \
                .select_related.return_value \
                .prefetch_related.return_value = []
            return view.post(_req({"items": [{
                "dish_slug": "pizza", "qty": 1,
                "note": note}]}), 1)

    def test_bad_append_item_note_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = self._post("No onion" + bad + "please")
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "invalid_items")

    def test_sound_append_item_note_reaches_dish(self):
        resp = self._post("بدون\u200dبصل\u200f")
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"),
                         "items_unavailable")


class Next124CReplyCustomerNotesTests(SimpleTestCase):
    def _reply(self, data):
        from menu.views import OwnerRatingReplyView

        rating = MagicMock()
        rating.owner_reply = ""
        rating.owner_reply_at = None
        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Rating") as mock_rating:
            mock_rating.objects.select_related.return_value \
                .get.return_value = rating
            resp = OwnerRatingReplyView().post(_req(data), 1)
            return resp, rating

    def test_bad_rating_reply_refused(self):
        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                resp, rating = self._reply(
                    {"reply": "Thanks" + bad + "again"})
                self.assertEqual(resp.status_code, 400, resp.data)
                rating.save.assert_not_called()
        for value in (123, True, ["Thanks"], {"r": 1}):
            with self.subTest(value=repr(value)):
                resp, rating = self._reply({"reply": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                rating.save.assert_not_called()

    def test_sound_rating_reply_still_posts(self):
        for reply in ("Thank you!",
                      "Line one\nLine two\tend",
                      "شكرا\u200dلكم\u200f"):
            with self.subTest(reply=repr(reply)):
                resp, rating = self._reply({"reply": reply})
                self.assertEqual(resp.status_code, 200, resp.data)
                rating.save.assert_called_once()

    def _notes(self, data):
        from menu.views import OwnerCustomerNotesView

        note_obj = SimpleNamespace(
            notes=(data.get("notes") or "").strip()
            if isinstance(data.get("notes"), str) else "")
        with patch("menu.views.Order") as mock_order, \
                patch("menu.views.CustomerNote") as mock_note:
            mock_order.objects.filter.return_value.exists \
                .return_value = True
            mock_note.objects.update_or_create.return_value = (
                note_obj, True)
            resp = OwnerCustomerNotesView().patch(
                _req(data), customer_id=42)
            return resp, mock_note

    def test_bad_customer_notes_refused(self):
        for bad in BAD_MULTI:
            with self.subTest(bad=repr(bad)):
                resp, mock_note = self._notes(
                    {"notes": "VIP" + bad + "guest"})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_notes")
                mock_note.objects.update_or_create \
                    .assert_not_called()
        for value in (123, True, ["VIP"], {"n": 1}):
            with self.subTest(value=repr(value)):
                resp, mock_note = self._notes({"notes": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_notes")
                mock_note.objects.update_or_create \
                    .assert_not_called()

    def test_sound_customer_notes_still_post(self):
        for data in ({"notes": "VIP customer"},
                     {"notes": "Line one\nLine two\tend"},
                     {"notes": "مهم\u200dجدا\u200f"},
                     {"notes": ""}, {}):
            with self.subTest(data=repr(data)):
                resp, _mock = self._notes(data)
                self.assertEqual(resp.status_code, 200, resp.data)
