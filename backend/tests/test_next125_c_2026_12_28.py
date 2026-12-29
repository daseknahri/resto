"""Kepoli next125 Track C: driver/payout/P1.

Fresh family verified on base (next124 residual lead):
the menu view note/reply/customer-notes lanes refuse
C0/DEL/C1 + invisible bidi/format controls (next124 C),
but void/comp reason, owner_note/cancel_note, section
name/color, waitlist fields and loyalty-grant reason
only judged type/length, and the closure-date label
truncated [:100] and crashed .strip() on a non-string
-- control/invisible text stored verbatim into the
audited reason/note, floor section, waitlist and
closure identity (a U+202E reverses what follows; a
NUL crashes the row create on Postgres). They now
refuse like the other view belts; closure label
refuses overlong/non-string instead of truncating/
crashing. Waitlist notes keep multiline newline/tab;
short lanes stay single-line; ZWNJ/ZWJ + LRM/RLM/ALM
marks, exact non-ASCII, absent/null and fitting caps
unchanged. Wallet OFF.
"""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e",
       "\u2066", "\u200b", "\u2028", "\ufeff", "\n")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


def _req(data, user_id=5):
    return SimpleNamespace(
        data=data, user=SimpleNamespace(id=user_id),
        tenant=SimpleNamespace(id=1, slug="acme"))


class Next125CVoidCompReasonTests(TransactionTestCase):
    def _post(self, view_name, data):
        import menu.views as views

        view = getattr(views, view_name)()
        with patch("menu.views._can_void_order_item",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views.Order") as mock_order:
            mock_order.objects.prefetch_related.return_value \
                .filter.return_value.first.return_value = None
            return view.post(_req(data), 999999, 1)

    def test_bad_void_comp_reason_refused(self):
        for view_name in ("StaffVoidOrderItemView",
                          "StaffCompOrderItemView"):
            for bad in BAD:
                with self.subTest(view=view_name,
                                  bad=repr(bad)):
                    resp = self._post(
                        view_name,
                        {"reason": "Burnt" + bad + "dish"})
                    self.assertEqual(resp.status_code, 400,
                                     resp.data)
                    self.assertEqual(resp.data.get("code"),
                                     "bad_reason")

    def test_sound_void_comp_reason_proceeds(self):
        for view_name, cap in (
                ("StaffVoidOrderItemView", 120),
                ("StaffCompOrderItemView", 300)):
            resp = self._post(view_name,
                              {"reason": "x" * cap})
            self.assertEqual(resp.status_code, 404, resp.data)
            resp = self._post(
                view_name,
                {"reason": "محروق\u200dجدا\u200f"})
            self.assertEqual(resp.status_code, 404, resp.data)


class Next125COwnerCancelNoteTests(TransactionTestCase):
    def _patch(self, data):
        from menu.views import OwnerOrderStatusUpdateView

        req = SimpleNamespace(
            data=data, user=SimpleNamespace(id=5),
            tenant=None)
        with patch("menu.views._can_kitchen",
                   return_value=True), \
                patch("menu.views._is_kitchen_only",
                      return_value=False), \
                patch("menu.views._staff_clocked_in",
                      return_value=True), \
                patch("menu.views."
                      "_cross_branch_response_for_order_id",
                      return_value=None), \
                patch("menu.views.transaction") as mock_tx, \
                patch("menu.views.Order") as mock_order:
            mock_tx.atomic.return_value.__enter__ \
                .return_value = None
            mock_tx.atomic.return_value.__exit__ \
                .return_value = False
            mock_order.objects.select_for_update.return_value \
                .select_related.return_value.filter \
                .return_value.first.return_value = None
            return OwnerOrderStatusUpdateView().patch(
                req, 999999)

    def test_bad_owner_cancel_note_refused(self):
        for bad in BAD:
            with self.subTest(field="owner_note",
                              bad=repr(bad)):
                resp = self._patch(
                    {"owner_note": "VIP" + bad + "guest"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_owner_note")
            with self.subTest(field="cancel_note",
                              bad=repr(bad)):
                resp = self._patch(
                    {"status": "cancelled",
                     "cancel_note": "Late" + bad + "guest"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_cancel_note")

    def test_sound_owner_cancel_note_proceeds(self):
        resp = self._patch({"cancel_note": "x" * 300,
                            "owner_note": "x" * 500})
        self.assertEqual(resp.status_code, 404, resp.data)


def _section():
    return SimpleNamespace(
        id=3, name="Terrace", color="#123456", position=1,
        is_active=True, save=MagicMock(),
        refresh_from_db=MagicMock(),
        tables=SimpleNamespace(all=lambda: []),
        servers=SimpleNamespace(all=lambda: []))


class Next125CSectionTextTests(SimpleTestCase):
    def _create(self, data):
        from menu.views import OwnerSectionListCreateView

        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.count.return_value = 2
            mock_ts.objects.create.return_value = _section()
            resp = OwnerSectionListCreateView().post(
                _req(data))
        return resp, mock_ts

    def _patch_section(self, data):
        from menu.views import OwnerSectionDetailView

        section = _section()
        with patch("menu.views.TableSection") as mock_ts:
            mock_ts.objects.filter.return_value.first \
                .return_value = section
            resp = OwnerSectionDetailView().patch(
                _req(data), 3)
        return resp, section

    def test_bad_section_name_color_refused(self):
        for bad in BAD:
            with self.subTest(field="name", bad=repr(bad)):
                resp, mock_ts = self._create(
                    {"name": "Terrace" + bad + "x"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_name")
                mock_ts.objects.create.assert_not_called()
            with self.subTest(field="color", bad=repr(bad)):
                resp, mock_ts = self._create(
                    {"name": "Bar",
                     "color": "#12" + bad + "45"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_color")
                mock_ts.objects.create.assert_not_called()
        for data in ({"name": "Patio\u202ex"},
                     {"color": "#12\u202e45"}):
            with self.subTest(data=repr(data)):
                resp, section = self._patch_section(data)
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                section.save.assert_not_called()

    def test_sound_section_still_passes(self):
        resp, _mock = self._create(
            {"name": "x" * 60, "color": "#12345678"})
        self.assertEqual(resp.status_code, 201, resp.data)
        resp, section = self._patch_section(
            {"name": "Patio", "color": "#abcdef"})
        self.assertEqual(resp.status_code, 200, resp.data)


class Next125CClosureLabelTests(SimpleTestCase):
    def _post(self, data):
        from menu.views import OwnerClosureDateListCreateView

        obj = SimpleNamespace(
            id=1, date=timezone.localdate(), label="Holiday")
        with patch("menu.models.ClosureDate") as mock_cd, \
                patch("menu.views."
                      "_bust_meta_cache_for_request"):
            mock_cd.objects.create.return_value = obj
            resp = OwnerClosureDateListCreateView().post(
                _req(data))
        return resp, mock_cd

    def test_bad_closure_label_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp, mock_cd = self._post(
                    {"date": "2026-12-25",
                     "label": "Holiday" + bad + "x"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_label")
                mock_cd.objects.create.assert_not_called()
        for value in ("x" * 101, 123, True, ["Holiday"]):
            with self.subTest(value=repr(value)[:20]):
                resp, mock_cd = self._post(
                    {"date": "2026-12-25", "label": value})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_label")
                mock_cd.objects.create.assert_not_called()

    def test_sound_closure_label_still_posts(self):
        for data in ({"date": "2026-12-25",
                      "label": "x" * 100},
                     {"date": "2026-12-25"},
                     {"date": "2026-12-25",
                      "label": "عيد\u200dسعيد\u200f"}):
            with self.subTest(data=repr(data)[:30]):
                resp, _mock = self._post(data)
                self.assertEqual(resp.status_code, 201,
                                 resp.data)


class Next125CWaitlistTextTests(TransactionTestCase):
    def _post(self, data):
        from menu.views import WaitlistJoinView

        base = {"name": "Alice", "phone": "0612345678",
                "booked_for": (
                    timezone.now()
                    + timedelta(days=1)).isoformat()}
        base.update(data)
        req = SimpleNamespace(data=base)
        with patch("menu.views.WaitlistEntry") as mock_we:
            mock_we.objects.create.return_value = MagicMock(
                id=3)
            resp = WaitlistJoinView().post(req)
        return resp, mock_we

    def test_bad_waitlist_fields_refused(self):
        for field, value in (
                ("name", "Alice"), ("phone", "0612"),
                ("email", "alice")):
            for bad in BAD:
                with self.subTest(field=field,
                                  bad=repr(bad)):
                    suffix = ("@example.com"
                              if field == "email" else "x")
                    resp, mock_we = self._post(
                        {field: value + bad + suffix})
                    self.assertEqual(resp.status_code, 400,
                                     resp.data)
                    self.assertEqual(
                        resp.data.get("code"),
                        f"bad_{field}")
                    mock_we.objects.create \
                        .assert_not_called()
        for bad in BAD_MULTI:
            with self.subTest(field="notes", bad=repr(bad)):
                resp, mock_we = self._post(
                    {"notes": "Window" + bad + "seat"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_notes")
                mock_we.objects.create.assert_not_called()

    def test_sound_waitlist_still_posts(self):
        resp, _mock = self._post(
            {"name": "Alice", "notes":
             "Line one\nLine two\tend"})
        self.assertEqual(resp.status_code, 201, resp.data)
        resp, _mock = self._post({})
        self.assertEqual(resp.status_code, 201, resp.data)


class Next125CLoyaltyReasonTests(TransactionTestCase):
    def _grant(self, data):
        from menu.views import OwnerCustomerLoyaltyGrantView

        req = SimpleNamespace(
            data=data,
            user=SimpleNamespace(
                id=5, is_authenticated=True,
                username="amina",
                get_full_name=lambda: "Amina"))
        with patch("menu.views.Order") as mock_order:
            mock_order.objects.filter.return_value.exists \
                .return_value = False
            return OwnerCustomerLoyaltyGrantView().post(
                req, 999999)

    def test_bad_loyalty_reason_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = self._grant(
                    {"delta": 5,
                     "reason": "Goodwill" + bad + "points"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_reason")

    def test_sound_loyalty_reason_proceeds(self):
        resp = self._grant({"delta": 5,
                            "reason": "x" * 500})
        self.assertNotEqual(resp.data.get("code"),
                            "bad_reason", resp.data)
