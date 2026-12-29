"""Kepoli next122 Track C: driver/payout/P1.

Fresh family verified on base (next121 residual lead): the
driver/payout text belts refuse C0/DEL/C1 + invisible
bidi/format controls, but the P1 menu serializer text lanes
never had that belt -- section/category/dish/option/group/
happy-hour/ingredient names, descriptions, disabled notes,
table labels, station, image URLs, i18n maps, dish tags and
attributes stored control/invisible characters verbatim,
spoofing the public menu identity (a U+202E reverses what
follows) while looking identical to plain text. They now
refuse like the payout belts. Multiline descriptions keep
their newline/tab lane; ZWNJ/ZWJ + LRM/RLM/ALM script
marks and exact non-ASCII stay allowed. Wallet OFF.
"""
from django.test import SimpleTestCase

BAD = ("\x00", "\x1f", "\x7f", "\x85", "\u202e", "\u2066",
       "\u200b", "\u2028", "\ufeff")


def _valid(cls, payload):
    ser = cls(data=payload, partial=True)
    return ser.is_valid(), ser.errors


class Next122CMenuNameBeltTests(SimpleTestCase):
    def test_bad_names_refused(self):
        from menu.serializers import (
            CategorySerializer, DishOptionSerializer,
            DishSerializer, HappyHourSerializer,
            IngredientSerializer, OptionGroupSerializer,
            OptionInGroupSerializer, SuperCategorySerializer,
            TableLinkSerializer)

        cases = [
            (SuperCategorySerializer, "name"),
            (SuperCategorySerializer, "disabled_note"),
            (SuperCategorySerializer, "description"),
            (DishOptionSerializer, "name"),
            (OptionInGroupSerializer, "name"),
            (OptionGroupSerializer, "name"),
            (DishSerializer, "name"),
            (DishSerializer, "description"),
            (CategorySerializer, "name"),
            (CategorySerializer, "description"),
            (CategorySerializer, "station"),
            (TableLinkSerializer, "label"),
            (HappyHourSerializer, "name"),
            (IngredientSerializer, "name"),
            (IngredientSerializer, "unit"),
        ]
        for cls, field in cases:
            for bad in BAD:
                with self.subTest(cls=cls.__name__, field=field,
                                  bad=repr(bad)):
                    ok, errors = _valid(
                        cls, {field: "Tajine" + bad + "Karim"})
                    self.assertFalse(ok)
                    self.assertIn(field, errors)

    def test_bad_image_url_refused(self):
        from menu.serializers import (
            CategorySerializer, DishSerializer,
            SuperCategorySerializer)

        for cls in (SuperCategorySerializer, DishSerializer,
                    CategorySerializer):
            for bad in BAD:
                with self.subTest(cls=cls.__name__, bad=repr(bad)):
                    ok, errors = _valid(cls, {
                        "image_url":
                            "https://example.com/a" + bad + "b.jpg"})
                    self.assertFalse(ok)
                    self.assertIn("image_url", errors)

    def test_sound_names_still_valid(self):
        from menu.serializers import (
            CategorySerializer, DishSerializer,
            SuperCategorySerializer, TableLinkSerializer)

        for cls, payload in (
                (SuperCategorySerializer, {"name": "Plats"}),
                (SuperCategorySerializer, {"name": "أطباق\u200f"}),
                (DishSerializer, {"name": "Tajine\u200dKarim"}),
                (DishSerializer,
                 {"description": "Line one\nLine two\tend"}),
                (CategorySerializer, {"name": "Grillades"}),
                (TableLinkSerializer, {"label": "Table 1"})):
            with self.subTest(cls=cls.__name__,
                              payload=repr(payload)):
                ok, errors = _valid(cls, payload)
                self.assertTrue(ok, errors)

    def test_bad_i18n_tags_attributes_refused(self):
        from menu.serializers import DishSerializer

        for payload in (
                {"name_i18n": {"fr": "Tajine\u202eKarim"}},
                {"description_i18n": {"ar": "وصف\x00سيئ"}},
                {"tags": ["spicy", "bad\u202etag"]},
                {"tags": ["bad\x1ftag"]},
                {"attributes": {"brand": "Karim\ufeffCo"}},
                {"attributes": {"sku": "ABC\x85123"}}):
            with self.subTest(payload=repr(payload)):
                ok, _errors = _valid(DishSerializer, payload)
                self.assertFalse(ok)

    def test_sound_i18n_tags_attributes_still_valid(self):
        from menu.serializers import DishSerializer

        for payload in (
                {"name_i18n": {"ar": "طاجين\u200f"}},
                {"description_i18n": {"fr": "Un\nDeux"}},
                {"tags": ["spicy", "مطعم"]},
                {"attributes": {"brand": "Karim Co",
                                "sku": "ABC-123"}}):
            with self.subTest(payload=repr(payload)):
                ok, errors = _valid(DishSerializer, payload)
                self.assertTrue(ok, errors)
