"""next147-B: template packs FR/AR (store first) + fitting-lite data truth.

Pure/SimpleTestCase: pack copy completeness, summaries carry localized
categories + honest photoless flag, apply seeds FR/AR name_i18n /
description_i18n for store packs and keeps every sample row draft.
No Darija strings: AR here is standard Arabic only.
"""
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from rest_framework import status
from rest_framework.test import APIRequestFactory

from accounts.models import User
from menu.menu_templates import (
    CATEGORY_I18N,
    STORE_DISH_I18N,
    STORE_PACK_KEYS,
    TEMPLATES,
    category_name_i18n,
    dish_i18n,
    template_summaries,
)
from menu.views import ApplyTemplateView


def _owner():
    u = MagicMock(spec=User)
    u.is_authenticated = True
    u.is_superuser = False
    u.is_staff = False
    u.is_platform_admin = False
    u.role = User.Roles.TENANT_OWNER
    u.tenant_id = 1
    u.Roles = User.Roles
    return u


@contextmanager
def _noop_atomic(*args, **kwargs):
    yield


class PackCopyTests(SimpleTestCase):
    def test_every_category_has_fr_and_ar(self):
        for key, tpl in TEMPLATES.items():
            for cat in tpl["categories"]:
                entry = CATEGORY_I18N.get(cat["name"])
                self.assertIsNotNone(entry, f"{key}:{cat['name']}")
                self.assertTrue(entry["fr"].strip(), cat["name"])
                self.assertTrue(entry["ar"].strip(), cat["name"])
                # Arabic copy must actually be Arabic script, not a copy
                # of the English/French string.
                self.assertTrue(
                    any("\u0600" <= ch <= "\u06ff" for ch in entry["ar"]),
                    cat["name"],
                )

    def test_store_packs_are_the_store_business_types(self):
        expected = {
            k for k, v in TEMPLATES.items()
            if v["business_type"] in ("grocery", "retail", "pharmacy", "other")
        }
        self.assertEqual(set(STORE_PACK_KEYS), expected)
        self.assertIn("hygiene_b2b", STORE_PACK_KEYS)  # Magic Stic shape

    def test_every_store_dish_has_fr_ar_name_and_description(self):
        for key in STORE_PACK_KEYS:
            for cat in TEMPLATES[key]["categories"]:
                for dish in cat["dishes"]:
                    entry = STORE_DISH_I18N[key][dish["name"]]
                    for loc in ("fr", "ar"):
                        self.assertTrue(entry[loc]["name"].strip(), (key, dish["name"], loc))
                        self.assertTrue(
                            entry[loc]["description"].strip(), (key, dish["name"], loc)
                        )
                    self.assertTrue(
                        any("\u0600" <= ch <= "\u06ff" for ch in entry["ar"]["name"]),
                        (key, dish["name"]),
                    )

    def test_no_stale_store_copy_keys(self):
        for key, dishes in STORE_DISH_I18N.items():
            real = {
                d["name"]
                for c in TEMPLATES[key]["categories"]
                for d in c["dishes"]
            }
            self.assertEqual(set(dishes), real, key)

    def test_summaries_localized_categories_and_photoless_truth(self):
        sums = {s["key"]: s for s in template_summaries()}
        for key, s in sums.items():
            cats = TEMPLATES[key]["categories"]
            self.assertEqual(len(s["categories_i18n"]["fr"]), len(cats), key)
            self.assertEqual(len(s["categories_i18n"]["ar"]), len(cats), key)
            self.assertEqual(
                s["categories_i18n"]["fr"],
                [CATEGORY_I18N[c["name"]]["fr"] for c in cats],
                key,
            )
            # No invented photos: every pack honestly reports none.
            self.assertIs(s["sample_photos"], False, key)

    def test_helpers_shape(self):
        self.assertEqual(
            set(category_name_i18n("Pantry")), {"en", "fr", "ar"}
        )
        name_i18n, desc_i18n = dish_i18n(
            "grocery", {"name": "Rice 1kg", "description": "Long-grain."}
        )
        self.assertEqual(name_i18n["en"], "Rice 1kg")
        self.assertTrue(name_i18n["fr"] and name_i18n["ar"])
        self.assertTrue(desc_i18n["fr"] and desc_i18n["ar"])
        # Non-store pack dish: no invented translation, empty maps.
        self.assertEqual(
            dish_i18n("cafe", {"name": "Espresso", "description": "x"}),
            ({}, {}),
        )


class ApplyStorePackI18nTests(SimpleTestCase):
    def test_apply_grocery_seeds_fr_ar_and_stays_draft(self):
        factory = APIRequestFactory()
        req = factory.post(
            "/api/owner/apply-template/", {"template": "grocery"}, format="json"
        )
        req.user = _owner()
        req.tenant = SimpleNamespace(id=1, schema_name="tenant1")
        prof = MagicMock()
        prof.business_type = "grocery"
        with patch("django.db.transaction.atomic", _noop_atomic), \
             patch("menu.views.Profile") as mock_profile, \
             patch("menu.views.SuperCategory") as mock_sc, \
             patch("menu.views.Category") as mock_cat, \
             patch("menu.views.Dish") as mock_dish:
            mock_profile.objects.filter.return_value.first.return_value = prof
            mock_sc.objects.order_by.return_value.first.return_value = MagicMock(id=1)
            mock_cat.objects.filter.return_value.first.return_value = None
            mock_cat.objects.filter.return_value.exists.return_value = False
            mock_cat.objects.count.return_value = 0
            mock_cat.objects.create.return_value = MagicMock()
            mock_dish.objects.filter.return_value.exists.return_value = False
            mock_dish.objects.create.return_value = MagicMock()
            resp = ApplyTemplateView.as_view()(req)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        for call in mock_cat.objects.create.call_args_list:
            self.assertIs(call.kwargs.get("is_published"), False)
            self.assertTrue(call.kwargs["name_i18n"]["fr"])
            self.assertTrue(call.kwargs["name_i18n"]["ar"])
        self.assertTrue(mock_dish.objects.create.call_args_list)
        for call in mock_dish.objects.create.call_args_list:
            # Example items still cannot go live untouched: draft only,
            # no photo invented for them.
            self.assertIs(call.kwargs.get("is_published"), False)
            self.assertNotIn("image", call.kwargs)
            self.assertTrue(call.kwargs["name_i18n"]["fr"])
            self.assertTrue(call.kwargs["name_i18n"]["ar"])
            self.assertTrue(call.kwargs["description_i18n"]["fr"])
            self.assertTrue(call.kwargs["description_i18n"]["ar"])
