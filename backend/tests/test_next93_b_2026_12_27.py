"""Kepoli next93 Track B: chat author_name + claim-order belts.

Residual (next92 B): chat author_name derived truncation
[:80] -- a long profile name was silently cut in the
persisted staff message. First fitting candidate wins now
(full name, then first name, then email local part, then
"Staff"); nothing is truncated and posting never refuses
over a profile name. Fresh same lane: claim-order
restaurant/tenant_slug non-string crashed .strip() as a
500 and order_number str()-coerced/truncated [:20], so a
number or an overlong value sharing a 20-char prefix could
claim that order (phone match still required). Real text
within cap only, refused before any lookup/mutation.
Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase

from accounts.views import CustomerClaimOrderView
from menu.chat_views import StaffChatView


class Next93BChatAuthorTests(TransactionTestCase):
    def _post(self, user):
        req = SimpleNamespace(data={"body": "hello"}, user=user,
                              tenant=None)
        created = {}

        def fake_create(**kwargs):
            created.update(kwargs)
            return SimpleNamespace(
                id=1, author_name=kwargs["author_name"],
                body=kwargs["body"],
                created_at=MagicMock(
                    isoformat=lambda: "2026-12-27T00:00:00+00:00"))

        with patch("menu.chat_views.StaffMessage") as mock_msg, \
                patch("menu.chat_views.broadcast"):
            mock_msg.objects.create.side_effect = fake_create
            resp = StaffChatView().post(req)
            return resp, created

    def test_long_full_name_falls_back_not_truncated(self):
        user = SimpleNamespace(
            get_full_name=lambda: "A" * 100,
            first_name="Yassir", email="yassir@x.ma")
        resp, created = self._post(user)
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(created["author_name"], "Yassir")

    def test_all_long_falls_back_to_staff(self):
        user = SimpleNamespace(
            get_full_name=lambda: "A" * 100,
            first_name="B" * 90, email=("c" * 90) + "@x.ma")
        resp, created = self._post(user)
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(created["author_name"], "Staff")

    def test_fitting_name_unchanged(self):
        user = SimpleNamespace(
            get_full_name=lambda: "Yassir Nahri",
            first_name="Yassir", email="yassir@x.ma")
        resp, created = self._post(user)
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(created["author_name"], "Yassir Nahri")
        user = SimpleNamespace(
            get_full_name=lambda: "", first_name="",
            email="yassir@x.ma")
        resp, created = self._post(user)
        self.assertEqual(created["author_name"], "yassir")


class Next93BClaimOrderTests(TransactionTestCase):
    def _post(self, data):
        req = SimpleNamespace(data=data)
        customer = SimpleNamespace(
            id=7, phone_digits="212612345678",
            phone_verified=True)

        class FakeTenant:
            class DoesNotExist(Exception):
                pass

            objects = MagicMock()
            objects.get.side_effect = DoesNotExist

        with patch("accounts.views.customer_or_none",
                   return_value=customer), \
                patch("tenancy.models.Tenant", FakeTenant):
            return CustomerClaimOrderView().post(req)

    def test_slug_nonstring_refused_no_500(self):
        for data in ({"restaurant": 123,
                      "order_number": "ORD-1"},
                     {"restaurant": ["resto"],
                      "order_number": "ORD-1"},
                     {"tenant_slug": {"s": "resto"},
                      "order_number": "ORD-1"}):
            with self.subTest(data=repr(data)):
                resp = self._post(data)
                self.assertEqual(resp.status_code, 400, resp.data)

    def test_order_number_coerced_or_overlong_refused(self):
        for value in (123, True, ["ORD-1"], "O" * 21):
            with self.subTest(value=repr(value)):
                resp = self._post(
                    {"restaurant": "resto",
                     "order_number": value})
                self.assertEqual(resp.status_code, 400, resp.data)
                self.assertEqual(resp.data.get("code"),
                                 "bad_order_number")

    def test_fitting_proceeds_to_lookup(self):
        resp = self._post({"restaurant": "Resto",
                           "order_number": "ORD-1"})
        self.assertEqual(resp.status_code, 404, resp.data)
        self.assertEqual(resp.data.get("code"), "not_found")
