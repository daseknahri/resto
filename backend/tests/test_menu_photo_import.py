"""Menu-photo import (16 Dec 2026): parse/sanitize + extract/confirm views.

Mock-based SimpleTestCase (no DB, no network): the provider call is patched
at menu.views' import site; confirm is tested through the real row importer
with mocked model managers via _import_menu_rows patch.
"""
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.photo_import import parse_extraction
from menu.views import OwnerMenuPhotoConfirmView, OwnerMenuPhotoExtractView


class ParseExtractionTests(SimpleTestCase):
    def test_clean_json(self):
        raw = json.dumps({"categories": [
            {"name": "Plats", "dishes": [
                {"name": "Tajine poulet", "description": "Citron confit", "price": 65},
                {"name": "Couscous", "description": "", "price": "55,50 DH"},
            ]},
        ]})
        out = parse_extraction(raw)
        self.assertEqual(out["dish_count"], 2)
        self.assertEqual(out["categories"][0]["dishes"][0]["price"], "65.00")
        self.assertEqual(out["categories"][0]["dishes"][1]["price"], "55.50")
        self.assertEqual(out["missing_price_count"], 0)

    def test_unreadable_price_is_null_never_invented(self):
        raw = json.dumps({"categories": [{"name": "Plats", "dishes": [
            {"name": "Plat du jour", "price": None},
            {"name": "Soupe", "price": "illisible"},
            {"name": "Salade", "price": 0},
            {"name": "Frites", "price": -5},
        ]}]})
        out = parse_extraction(raw)
        self.assertEqual(out["missing_price_count"], 4)
        for dish in out["categories"][0]["dishes"]:
            self.assertIsNone(dish["price"])
            self.assertTrue(dish["price_missing"])

    def test_fences_prose_duplicates_and_garbage(self):
        raw = "Voici le menu:\n```json\n" + json.dumps({"categories": [
            {"name": "Boissons", "dishes": [
                {"name": "Thé", "price": 15},
                {"name": "thé", "price": 15},
                {"name": "", "price": 10},
            ]},
            {"name": "Vide", "dishes": []},
        ]}) + "\n```"
        out = parse_extraction(raw)
        self.assertEqual(out["dish_count"], 1)
        self.assertEqual(len(out["categories"]), 1)
        self.assertEqual(parse_extraction("not json")["dish_count"], 0)
        self.assertEqual(parse_extraction("")["dish_count"], 0)
        self.assertEqual(parse_extraction('{"categories": []}')["dish_count"], 0)


def _owner(tenant_id=1):
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = tenant_id
    u.Roles = User.Roles
    u.pk = 5
    u.id = 5
    u.effective_perm_edit_menu = MagicMock(return_value=True)
    return u


class PhotoExtractViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerMenuPhotoExtractView.as_view()

    def _post(self, user=None, with_file=True):
        data = {}
        if with_file:
            data["image"] = SimpleUploadedFile("menu.jpg", b"\xff\xd8fake",
                                               content_type="image/jpeg")
        req = self.factory.post("/api/owner/menu/photo-import/extract/",
                                data, format="multipart")
        req.user = user or _owner()
        req.tenant = SimpleNamespace(id=1, slug="atlas", name="Atlas")
        return self.view(req)

    def test_outsider_403(self):
        self.assertEqual(self._post(user=_owner(tenant_id=99)).status_code,
                         status.HTTP_403_FORBIDDEN)

    def test_no_file_400(self):
        with patch("accounts.throttles.MenuPhotoImportThrottle.allow_request",
                   return_value=True):
            resp = self._post(with_file=False)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["code"], "no_file")

    @override_settings(OPENROUTER_API_KEY="")
    def test_not_configured_503_honest(self):
        with patch("accounts.throttles.MenuPhotoImportThrottle.allow_request",
                   return_value=True):
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(resp.data["code"], "not_configured")

    def test_extract_writes_nothing_and_flags_duplicates(self):
        result = {"categories": [{"name": "Plats", "dishes": [
            {"name": "Tajine", "description": "", "price": "65.00",
             "price_missing": False},
        ]}], "dish_count": 1, "missing_price_count": 0}
        existing = SimpleNamespace(
            name="Tajine", category=SimpleNamespace(name="Plats"))
        with patch("accounts.throttles.MenuPhotoImportThrottle.allow_request",
                   return_value=True), \
             patch("menu.photo_import.extract_menu_from_photo",
                   return_value=result), \
             patch("menu.views.Dish") as dish_model:
            dish_model.objects.select_related.return_value.all.return_value = [existing]
            resp = self._post()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data["categories"][0]["dishes"][0]["already_exists"])
        dish_model.objects.create.assert_not_called()


class PhotoConfirmViewTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = OwnerMenuPhotoConfirmView.as_view()

    def _post(self, payload, user=None):
        req = self.factory.post("/api/owner/menu/photo-import/confirm/",
                                payload, format="json")
        req.user = user or _owner()
        req.tenant = SimpleNamespace(id=1, slug="atlas", name="Atlas")
        return self.view(req)

    def test_empty_400(self):
        resp = self._post({"categories": []})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_confirm_creates_drafts_via_importer(self):
        payload = {"categories": [{"name": "Plats", "dishes": [
            {"name": "Tajine", "description": "", "price": "65.00"},
            {"name": "Sans prix", "description": "", "price": None},
        ]}]}
        with patch("menu.views.get_or_create_default_super_category",
                   return_value=SimpleNamespace(id=1)), \
             patch("menu.views._import_menu_rows",
                   return_value=(1, 1, 1, ["Row 3: invalid price ''"])) as importer, \
             patch("menu.views.transaction"), \
             patch("menu.views._bust_menu_cache"):
            resp = self._post(payload)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["created_dishes"], 1)
        self.assertTrue(resp.data["drafts"])
        # Drafts, not published: the owner reviews before going public.
        self.assertEqual(importer.call_args.kwargs.get("published"), False)
        rows = list(importer.call_args.args[0])
        self.assertEqual(rows[0]["dish_name"], "Tajine")
        self.assertEqual(rows[1]["price"], "")
