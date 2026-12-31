"""Kepoli next126 Track C: driver/payout/P1.

Fresh family verified on base (next125 residual lead):
menu void/comp/owner/cancel/section/waitlist/loyalty
text refuses control/invisible characters (next125 C)
and ingredient name/unit refuse them via the serializer
belt, but drawer open/close note (truncated [:300]),
drawer transaction reason, branch name/slug/address/
phone/whatsapp (plain ModelSerializer) and wallet
topup/charge note only judged type/length --
control/invisible text stored verbatim into the
audited drawer/branch/ledger identity (a U+202E
reverses what follows; a NUL crashes the row create
on Postgres), and an overlong drawer note truncated
silently. They now refuse like the other view belts;
drawer note refuses overlong instead of truncating.
Branch address keeps multiline newline/tab; short
lanes stay single-line; ZWNJ/ZWJ + LRM/RLM/ALM marks,
exact non-ASCII, absent/null and fitting caps unchanged.
Combined integrator: the numeric drawer-open note pin is
superseded by heavy29 B (non-text note is a clean 400);
overlong note with an idempotency key stays accepted with
the full note bound in the fingerprint (heavy31 B).
Wallet OFF.
"""
from datetime import datetime, timezone as dt_timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TransactionTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e",
       "\u2066", "\u200b", "\u2028", "\ufeff", "\n")
BAD_MULTI = ("\x00", "\x85", "\u202e", "\ufeff")


def _req(data, tenant=None):
    return SimpleNamespace(
        data=data,
        user=SimpleNamespace(
            id=5, username="owner",
            is_authenticated=True,
            get_full_name=lambda: "Owner"),
        tenant=tenant or SimpleNamespace(
            id=1, slug="acme", schema_name="acme"))


class Next126CDrawerTextTests(TransactionTestCase):
    def test_bad_drawer_open_note_refused(self):
        from menu.views import DrawerOpenView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = DrawerOpenView().post(_req(
                    {"opening_float": "10",
                     "note": "Float" + bad + "counted"}))
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")
        resp = DrawerOpenView().post(_req(
            {"opening_float": "10", "note": "x" * 301}))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_note")

    def test_sound_drawer_open_note_proceeds(self):
        from menu.views import DrawerOpenView

        session = SimpleNamespace(
            id=1, status="open", opened_by_name="Owner",
            opening_float="10.00",
            opened_at=datetime.now(dt_timezone.utc),
            closed_at=None, closed_by_name="",
            counted_total=None, expected_total=None,
            over_short=None, note="")
        for note in ("x" * 300, "محسوب\u200dجدا\u200f",
                     "", None):
            with self.subTest(note=repr(note)[:24]):
                with patch("menu.views.transaction") as tx, \
                        patch("menu.views.DrawerSession") as ds:
                    tx.atomic.return_value.__enter__ \
                        .return_value = None
                    tx.atomic.return_value.__exit__ \
                        .return_value = False
                    ds.objects.filter.return_value \
                        .exists.return_value = False
                    ds.objects.create.return_value = session
                    resp = DrawerOpenView().post(_req(
                        {"opening_float": "10",
                         "note": note}))
                self.assertEqual(resp.status_code, 201,
                                 resp.data)

    def test_bad_drawer_close_note_refused(self):
        from menu.views import DrawerCloseView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = DrawerCloseView().post(_req(
                    {"counted_total": "10",
                     "note": "Short" + bad + "till"}))
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")
        resp = DrawerCloseView().post(_req(
            {"counted_total": "10", "note": "x" * 301}))
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data.get("code"), "bad_note")

    def test_sound_drawer_close_note_proceeds(self):
        from menu.views import DrawerCloseView

        for note in ("x" * 300, "ناقص\u200dجدا\u200f", ""):
            with self.subTest(note=repr(note)[:24]):
                with patch("menu.views.transaction") as tx, \
                        patch("menu.views.DrawerSession") as ds:
                    tx.atomic.return_value.__enter__ \
                        .return_value = None
                    tx.atomic.return_value.__exit__ \
                        .return_value = False
                    ds.Status.OPEN = "open"
                    ds.objects.select_for_update \
                        .return_value.filter.return_value \
                        .order_by.return_value.first \
                        .return_value = None
                    resp = DrawerCloseView().post(_req(
                        {"counted_total": "10",
                         "note": note}))
                self.assertEqual(resp.status_code, 404,
                                 resp.data)

    def test_bad_drawer_reason_refused(self):
        from menu.views import DrawerTransactionView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = DrawerTransactionView().post(_req(
                    {"kind": "pay_in", "amount": "5",
                     "reason": "Milk" + bad + "supplier"}))
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_reason")

    def test_sound_drawer_reason_proceeds(self):
        from menu.views import DrawerTransactionView

        for reason in ("x" * 200, "حليب\u200dطازج\u200f", ""):
            with self.subTest(reason=repr(reason)[:24]):
                with patch("menu.views.DrawerSession") as ds:
                    ds.Status.OPEN = "open"
                    ds.objects.filter.return_value \
                        .order_by.return_value.first \
                        .return_value = None
                    resp = DrawerTransactionView().post(
                        _req({"kind": "pay_in",
                              "amount": "5",
                              "reason": reason}))
                self.assertEqual(resp.status_code, 404,
                                 resp.data)


class Next126CBranchTextTests(SimpleTestCase):
    def _serializer(self, data):
        from menu.views import BranchSerializer
        from rest_framework.validators import (
            UniqueValidator)

        serializer = BranchSerializer(data=data)
        # Slug uniqueness queries the tenant schema; the
        # text belt is the lane under proof.
        serializer.fields["slug"].validators = [
            v for v in
            serializer.fields["slug"].validators
            if not isinstance(v, UniqueValidator)]
        return serializer

    def test_bad_branch_text_refused(self):
        base = {"name": "Annex", "slug": "annex"}
        for field in ("name", "phone", "whatsapp"):
            for bad in BAD:
                with self.subTest(field=field,
                                  bad=repr(bad)):
                    data = dict(base)
                    data[field] = "A" + bad + "B"
                    self.assertFalse(
                        self._serializer(data).is_valid())
        for bad in BAD_MULTI:
            with self.subTest(field="address",
                              bad=repr(bad)):
                data = dict(base)
                data["address"] = "Rue 1" + bad + "Tanger"
                self.assertFalse(
                    self._serializer(data).is_valid())

    def test_sound_branch_text_kept(self):
        for data in (
                {"name": "Annex", "slug": "annex",
                 "phone": "+212600000000"},
                {"name": "ملحق\u200dالمدينة\u200f",
                 "slug": "annex-2",
                 "address": "Rue 1\nTanger\tCentre"},
                {"name": "Annex", "slug": "annex-3",
                 "address": "", "phone": "",
                 "whatsapp": ""}):
            with self.subTest(data=repr(data)[:40]):
                serializer = self._serializer(data)
                self.assertTrue(serializer.is_valid(),
                                serializer.errors)


class Next126CWalletNoteTests(TransactionTestCase):
    def test_bad_topup_note_refused(self):
        from menu.views import OwnerWalletTopupView

        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = OwnerWalletTopupView().post(_req(
                    {"amount": "10",
                     "note": "Credit" + bad + "goodwill"}))
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")

    def test_sound_topup_note_proceeds(self):
        from menu.views import OwnerWalletTopupView

        for note in ("x" * 200, "رصيد\u200dهدية\u200f", ""):
            with self.subTest(note=repr(note)[:24]):
                resp = OwnerWalletTopupView().post(_req(
                    {"amount": "bad-amount", "note": note}))
                # Amount lane refuses after the note door:
                # the sound note was not the refusal.
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertNotEqual(
                    resp.data.get("code"), "bad_note")

    def _charge(self, data):
        from menu.views import OwnerWalletChargeView

        with patch("menu.views._can_edit_tenant_order",
                   return_value=True), \
                patch("menu.views._staff_clocked_in",
                      return_value=True):
            return OwnerWalletChargeView().post(_req(data))

    def test_bad_charge_note_refused(self):
        for bad in BAD:
            with self.subTest(bad=repr(bad)):
                resp = self._charge(
                    {"token": "t", "amount": "10",
                     "note": "Charge" + bad + "table"})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_note")

    def test_sound_charge_note_proceeds(self):
        for note in ("x" * 200, "طاولة\u200dخمسة\u200f", ""):
            with self.subTest(note=repr(note)[:24]):
                resp = self._charge(
                    {"token": "bad-token", "amount": "10",
                     "note": note})
                self.assertEqual(resp.status_code, 400,
                                 resp.data)
                self.assertNotEqual(
                    resp.data.get("code"), "bad_note")
