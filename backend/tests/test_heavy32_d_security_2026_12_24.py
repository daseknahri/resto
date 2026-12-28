"""Kepoli heavy32 Track D security/privacy proof (red-first).

Residuals from heavy31-D:
1. Guest table-session pay-wallet lanes were not swept: split_key /
   idempotency_key lists were str()-coerced and stored ("['x']" as
   the split/dedup key), and svc.pay_session crashed (TypeError,
   500) on a non-iterable item_ids in the idempotency fingerprint
   before any validation -- staff pay shared the crash. Garbage
   shares/item_ids in non-split modes were fingerprinted raw.
2. Direct-call (non-HTTP) non-object bodies crashed .data.get on
   the table-session doors (the ObjectJSONParser is the HTTP
   guarantee; direct handler calls bypass it). Staff doors must
   refuse invalid_body after the staff gate; the guest door after
   participant proof, so the anti-oracle 404 shape is preserved.
3. Staff merge/move target ids: a list/dict target_session_id /
   table_id reached the ORM pk filter (500) instead of the same
   not_found shape as an unknown id. Split-preview mode lists were
   str()-coerced into bad_split_mode instead of bad_mode.
Wallet OFF throughout; no money moves in these tests.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TransactionTestCase

BAD = ["x"]


def req(data, **kw):
    kw.setdefault("user", SimpleNamespace(id=1, is_authenticated=True))
    kw.setdefault("query_params", {})
    kw.setdefault("tenant", None)
    kw.setdefault("headers", {})
    return SimpleNamespace(data=data, **kw)


class GuestPayLaneTests(TransactionTestCase):
    def assertBad(self, resp, code):
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def _guest_post(self, data, action="pay-wallet"):
        from menu.table_session_views import GuestTableSessionActionView

        table = SimpleNamespace(pk=1, slug="t1", label="T1")
        session = SimpleNamespace(pk=999999)
        participant = SimpleNamespace(pk=1)
        customer = SimpleNamespace(pk=7)
        with patch("menu.table_session_views.TableLink") as TL, \
                patch("menu.table_session_views.svc.live_session_for_table",
                      return_value=session), \
                patch("menu.table_session_views._guest_participant",
                      return_value=participant), \
                patch("menu.table_session_views.customer_or_none",
                      return_value=customer):
            TL.objects.filter.return_value.first.return_value = table
            return GuestTableSessionActionView().post(
                req(data), table_slug="t1", action=action)

    def test_guest_pay_text_lanes_strict(self):
        for field in ("split_key", "idempotency_key", "split_mode"):
            with self.subTest(field=field):
                resp = self._guest_post({"amount": "10", field: BAD})
                self.assertBad(resp, f"bad_{field}")

    def test_guest_pay_amount_garbage(self):
        for amount in (BAD, {"x": 1}, True):
            with self.subTest(amount=amount):
                resp = self._guest_post({"amount": amount})
                self.assertBad(resp, "bad_amount")

    def test_guest_direct_nonobject_body(self):
        for action in ("pay-wallet", "ask-bill"):
            with self.subTest(action=action):
                resp = self._guest_post(BAD, action=action)
                self.assertBad(resp, "invalid_body")


class PaySessionServiceLaneTests(TransactionTestCase):
    def assertSessionBad(self, code, **kw):
        from menu import table_session_service as svc

        session = SimpleNamespace(pk=999999)
        with self.assertRaises(svc.SessionError) as ctx:
            svc.pay_session(session, method="wallet", **kw)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(ctx.exception.http_status, 400)

    def test_item_ids_garbage_refused_before_fingerprint(self):
        # item_ids=5 crashed the fingerprint join (TypeError, 500);
        # "12"/{"a":1} fingerprinted char/key-wise and paid full.
        for item_ids in (5, True, "12", {"a": 1}, [BAD], [0], [1.5]):
            with self.subTest(item_ids=item_ids):
                self.assertSessionBad("bad_item_ids", item_ids=item_ids)

    def test_shares_garbage_refused(self):
        for shares in (BAD, {"x": 1}, True, 0, 51, 2.5):
            with self.subTest(shares=shares):
                self.assertSessionBad("bad_shares", shares=shares)

    def test_text_lanes_strict_in_service(self):
        self.assertSessionBad("bad_split_key", split_key=BAD)
        self.assertSessionBad("bad_idempotency_key", idempotency_key=BAD)
        self.assertSessionBad("bad_note", note=BAD)
        self.assertSessionBad("bad_split_mode", split_mode=BAD)


class StaffTableSessionDirectCallTests(TransactionTestCase):
    def assertBad(self, resp, code, status_code=400):
        self.assertEqual(resp.status_code, status_code, resp.data)
        self.assertEqual(resp.data.get("code"), code, resp.data)

    def test_staff_doors_direct_nonobject_body(self):
        from menu.table_session_views import (
            StaffRoundConfirmView, StaffTableSessionActionView,
            StaffTableSessionOpenView, StaffTableSessionPayView,
            StaffTableSessionSplitView)

        with patch("menu.table_session_views._staff_gate",
                   return_value=None):
            resp = StaffTableSessionPayView().post(
                req(BAD), session_id=999999)
            self.assertBad(resp, "invalid_body")
            resp = StaffTableSessionSplitView().post(
                req(BAD), session_id=999999)
            self.assertBad(resp, "invalid_body")
            resp = StaffTableSessionOpenView().post(req(BAD), table_id=1)
            self.assertBad(resp, "invalid_body")
            resp = StaffTableSessionActionView().post(
                req(BAD), session_id=999999, action="clean")
            self.assertBad(resp, "invalid_body")
            view = StaffRoundConfirmView()
            view.action = "reject"
            resp = view.post(req(BAD), order_id=999999)
            self.assertBad(resp, "invalid_body")

    def test_merge_move_garbage_target_id_not_found(self):
        from menu.table_session_views import StaffTableSessionActionView

        session = SimpleNamespace(pk=1, table=SimpleNamespace(slug="t1"))
        for action, field in (("merge", "target_session_id"),
                              ("move", "table_id")):
            for garbage in (BAD, {"x": 1}, True, 1.5, "abc"):
                with self.subTest(action=action, garbage=garbage):
                    with patch("menu.table_session_views._staff_gate",
                               return_value=None), \
                            patch("menu.table_session_views._get_session",
                                  return_value=session) as get_session, \
                            patch("menu.table_session_views._table_denied",
                                  return_value=None):
                        resp = StaffTableSessionActionView().post(
                            req({field: garbage}),
                            session_id=1, action=action)
                    # Union 28 Dec: next92 plain-pk hard 400
                    # supersedes the heavy32 404 shape.
                    self.assertBad(
                        resp,
                        "bad_target_session_id"
                        if action == "merge" else "bad_table_id",
                        400)
                    # Garbage id refused before any target lookup.
                    self.assertEqual(get_session.call_count, 1)

    def test_split_preview_mode_text_lane(self):
        from menu.table_session_views import StaffTableSessionSplitView

        session = SimpleNamespace(pk=1, table=SimpleNamespace(slug="t1"))
        with patch("menu.table_session_views._staff_gate",
                   return_value=None), \
                patch("menu.table_session_views._get_session",
                      return_value=session), \
                patch("menu.table_session_views._table_denied",
                      return_value=None):
            resp = StaffTableSessionSplitView().post(
                req({"mode": BAD}), session_id=1)
            self.assertBad(resp, "bad_mode")
