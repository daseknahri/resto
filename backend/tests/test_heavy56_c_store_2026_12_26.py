"""Heavy56 C store (26 Dec 2026): fresh store gaps off heavy55-integrate.

Proven gaps on e6e9fca0:
- Order owner_note is customer-visible (direct order status,
  marketplace order status, status email "Note from the team") and
  was never medicine-judged: "Doliprane back in stock, order
  online" advertised a medicine to the customer although campaign /
  winback / rating-reply / profile copy are all judged. The note is
  dual-use (kitchen/staff boards read it too), so customer emitters
  scrub it; owner/staff payloads keep the stored text.
- Public dish payload shipped the raw availability_schedule
  (future windows/days) although the marketplace treats the same
  schedule as a private cache carrier and only stamps the
  is_schedule_available verdict; no public FE surface reads the raw
  schedule (onboarding/owner preview does).
- Public branch list shipped per-branch timezone +
  business_hours_schedule although they are never evaluated (the
  open/close gate reads the Profile only; R7-19 removed them from
  the owner serializer for promising what the system does not do)
  and no FE surface reads them off the branch list.
- PWA manifest categorised every tenant as ["food"],
  including grocery/retail/pharmacy/other shops.
Parapharmacy copy passes; restaurant controls unchanged.
Medicines stay blocked; wallet untouched.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

MED_NOTE = "Doliprane back in stock - order online today"
PARA_NOTE = "Creme hydratante back in stock - order online today"


class OwnerNoteMedicineTests(SimpleTestCase):
    def test_public_owner_note_scrubs_medicine_passes_parapharmacy(self):
        from menu.pharmacy_guard import public_owner_note

        self.assertEqual(public_owner_note(MED_NOTE), "")
        self.assertEqual(public_owner_note(PARA_NOTE), PARA_NOTE)
        self.assertEqual(public_owner_note(""), "")
        self.assertEqual(public_owner_note(None), "")

    def test_customer_emitters_use_the_scrub(self):
        # Source pins: the three customer emitters must not ship the
        # raw stored note. Owner/staff payloads keep order.owner_note.
        import inspect

        import accounts.views as accounts_views
        import menu.views as menu_views

        menu_src = inspect.getsource(menu_views)
        accounts_src = inspect.getsource(accounts_views)
        self.assertIn("public_owner_note(order.owner_note)", menu_src)
        self.assertIn("public_owner_note(order.owner_note)",
                      accounts_src)
        self.assertNotIn(
            'lines.append(f"\\nNote from the team: {order.owner_note}")',
            menu_src)


class PublicPayloadInternalFieldTests(SimpleTestCase):
    def _model_dish(self):
        from menu.models import Category, Dish, SuperCategory

        sc = SuperCategory(id=1, name="Care", slug="care")
        cat = Category(id=2, name="Hygiene", slug="hygiene",
                       super_category=sc)
        dish = Dish(
            id=3, category=cat, name="Creme", slug="creme",
            price=Decimal("40.00"),
            availability_schedule={
                "days": ["mon"], "time_start": "09:00",
                "time_end": "12:00"})
        dish._prefetched_objects_cache = {
            "options": [], "option_groups": [], "combo_components": []}
        return dish

    def test_public_dish_hides_raw_availability_schedule(self):
        from menu.serializers import DishSerializer

        data = DishSerializer(self._model_dish(), context={}).data
        self.assertIsNone(data["availability_schedule"])
        self.assertIn("is_schedule_available", data)

    def test_owner_preview_keeps_availability_schedule(self):
        from menu.serializers import DishSerializer

        data = DishSerializer(
            self._model_dish(), context={"can_preview": True}).data
        self.assertEqual(
            data["availability_schedule"]["time_start"], "09:00")

    def test_public_branch_list_hides_unevaluated_hours(self):
        from menu.views import StorefrontBranchListView

        view = StorefrontBranchListView()
        view.request = SimpleNamespace(tenant=MagicMock(), method="GET")
        view._enforce_public_menu_policy = lambda: None
        view._profile = lambda: SimpleNamespace(
            address="1 Main St", phone="0600", whatsapp="0600",
            timezone="Africa/Casablanca",
            business_hours_schedule={"mon": {"open": "09:00"}})
        branch = SimpleNamespace(
            id=1, slug="main", name="Main", address="", phone="",
            whatsapp="", timezone="Europe/Paris",
            business_hours_schedule={"mon": {"open": "08:00"}},
            is_default=True)
        with patch("menu.views.Branch") as mock_branch:
            mock_branch.objects.filter.return_value.order_by \
                .return_value = [branch]
            resp = view.get(view.request)
        row = resp.data["branches"][0]
        self.assertEqual(row["name"], "Main")
        self.assertNotIn("timezone", row)
        self.assertNotIn("business_hours_schedule", row)


class ManifestShopCategoryTests(SimpleTestCase):
    def _manifest(self, business_type):
        from tenancy.api import AppManifestView

        view = AppManifestView()
        profile = SimpleNamespace(
            logo_url="", primary_color="#111111",
            secondary_color="#222222", business_type=business_type)
        tenant = SimpleNamespace(
            name="Shop", schema_name="tenant_shop", profile=profile)
        req = SimpleNamespace(tenant=tenant)
        resp = view.get(req)
        import json

        return json.loads(resp.content.decode("utf-8"))

    def test_shop_manifest_is_shopping_not_food(self):
        for bt in ("grocery", "retail", "pharmacy", "other",
                   "clothing"):
            self.assertEqual(
                self._manifest(bt)["categories"], ["shopping"], bt)

    def test_restaurant_manifest_stays_food(self):
        for bt in ("restaurant", "cafe", "bakery", ""):
            self.assertEqual(
                self._manifest(bt)["categories"], ["food"], bt)
