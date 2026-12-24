"""Kepoli next54 Track B: section / reorder-pool id list strictness.

Carried (next53 B residual): the floor-section PATCH and the
reorder-resolve option pool int()ed any isdigit() entry and
silently dropped the rest. A garbage table_ids/server_user_ids
entry therefore CLEARED membership (full-set replace with the
survivors) instead of refusing; a >4300-digit id crashed int()
as a 500; Arabic-Indic digits parsed onto a real id. The pool
also read a string char-by-char. Both lanes now refuse hard
400 before any mutation / resolution; clean ints, digit strings
and the intentional empty-set clear still work. Wallet OFF.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TransactionTestCase
from rest_framework.test import APIRequestFactory

from accounts.models import User

AR1 = "\u0661"


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_active = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.id = 5
    u.Roles = User.Roles
    return u


class Next54BTests(TransactionTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()

    def _patch_section(self, data):
        from menu.views import OwnerSectionDetailView

        req = self.factory.patch(
            "/api/owner/sections/1/", data, format="json")
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1)
        return OwnerSectionDetailView.as_view()(req, section_id=1)

    def test_section_garbage_ids_refused_before_mutation(self):
        bad_payloads = [
            {"table_ids": ["9" * 5000]},
            {"table_ids": [AR1]},
            {"table_ids": [1, "x"]},
            {"table_ids": [1.9]},
            {"table_ids": [True]},
            {"table_ids": [0]},
            {"table_ids": [2 ** 31]},
            {"server_user_ids": ["9" * 5000]},
            {"server_user_ids": [AR1]},
            {"server_user_ids": [9, None]},
            {"name": "New", "table_ids": ["x"]},
        ]
        for data in bad_payloads:
            with self.subTest(data=str(data)[:40]):
                with patch("menu.views.TableSection") as TS, \
                        patch("menu.views.TableLink") as TL:
                    section = MagicMock(id=1)
                    TS.objects.filter.return_value.first.return_value = section
                    resp = self._patch_section(data)
                    self.assertEqual(resp.status_code, 400)
                    self.assertEqual(resp.data["code"], "invalid_ids")
                    section.save.assert_not_called()
                    TL.objects.filter.assert_not_called()

    def test_section_clean_and_empty_ids_still_work(self):
        with patch("menu.views.TableSection") as TS, \
                patch("menu.views.TableLink") as TL:
            TS.objects.filter.return_value.first.return_value = MagicMock(id=1)
            resp = self._patch_section({"table_ids": [3, "4", 3]})
            self.assertEqual(resp.status_code, 200)
        with patch("menu.views.TableSection") as TS, \
                patch("menu.views.TableLink") as TL:
            TS.objects.filter.return_value.first.return_value = MagicMock(id=1)
            resp = self._patch_section({"table_ids": []})
            self.assertEqual(resp.status_code, 200)

    def _post_reorder(self, data):
        from menu.views import ReorderResolveView

        req = self.factory.post("/api/reorder-resolve/", data, format="json")
        req.user = MagicMock(is_authenticated=False)
        with patch.object(ReorderResolveView, "_tenant",
                          return_value=SimpleNamespace(id=1)), \
                patch.object(ReorderResolveView, "_profile_for_tenant",
                             return_value=SimpleNamespace()):
            return ReorderResolveView.as_view()(req)

    def test_reorder_pool_garbage_refused(self):
        for pool in (["9" * 5000], [AR1], [1, "x"], [1.9], [True],
                     [0], [2 ** 63], "12", 12):
            with self.subTest(pool=str(pool)[:30]):
                resp = self._post_reorder(
                    {"slugs": ["soup"], "option_ids": pool})
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.data["code"], "invalid_items")
