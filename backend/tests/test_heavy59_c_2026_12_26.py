"""Heavy59-C store: owner catalogue counts (dish_count /
category_count, incl. unpublished rows) shipped in the public
catalogue payload; owner preview keeps them for delete dialogs."""
from django.test import SimpleTestCase


def _category():
    from menu.models import Category, Dish
    cat = Category(id=7, name="Cleaning", slug="cleaning", description="",
                   image_url="", position=1, is_published=True,
                   is_temporarily_disabled=False, course=0, station="back",
                   tva_rate=None)
    dishes = []
    for i in (1, 2, 3):
        d = Dish(id=i, name=f"D{i}", slug=f"d{i}", price="10.00")
        d._prefetched_objects_cache = {"options": [], "option_groups": []}
        dishes.append(d)
    cat._prefetched_objects_cache = {"dishes": dishes}
    return cat


def _super():
    from menu.models import SuperCategory
    sup = SuperCategory(id=3, name="Home", slug="home", description="",
                        image_url="", position=1, is_published=True,
                        is_temporarily_disabled=False, disabled_note="")
    sup.category_count = 9
    return sup


class CatalogueCountLeakTests(SimpleTestCase):
    def test_public_category_hides_dish_count(self):
        from menu.serializers import CategorySerializer
        data = CategorySerializer(_category(), context={}).data
        self.assertIn(data["dish_count"], (None, 0))

    def test_preview_category_keeps_dish_count(self):
        from menu.serializers import CategorySerializer
        data = CategorySerializer(_category(), context={"can_preview": True}).data
        self.assertEqual(data["dish_count"], 3)

    def test_public_super_hides_category_count(self):
        from menu.serializers import SuperCategorySerializer
        data = SuperCategorySerializer(_super(), context={}).data
        self.assertIn(data["category_count"], (None, 0))

    def test_preview_super_keeps_category_count(self):
        from menu.serializers import SuperCategorySerializer
        data = SuperCategorySerializer(_super(), context={"can_preview": True}).data
        self.assertEqual(data["category_count"], 9)
