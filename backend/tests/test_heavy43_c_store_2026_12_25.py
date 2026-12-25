"""Heavy43 C store (25 Dec 2026): medicine dispatch re-check lanes +
unselected-variant moderation (heavy42 residuals).

Proven gaps on heavy42-integrate 6c0d5b13:
- Scheduled-release: a SCHEDULED order placed for a parapharmacy
  product whose row was renamed/flagged as a medicine before its
  slot released unchecked -- auto-accept confirmed it, decremented
  stock, captured commission and spawned+dispatched a driver job;
  even without auto-accept the release spawned the SEARCHING job.
- Driver-accept: a job whose order lines became medicine-blocked
  after owner confirm was still claimable by a driver (accounts
  had no pharmacy guard at all); pickup likewise.
- Medicine-named UNSELECTED variants were displayed publicly with
  prices (direct catalogue + marketplace menu); only selecting one
  was refused at checkout.
"""
import contextlib
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate


def _item(name="Creme hydratante", slug="creme", **kw):
    base = dict(dish_name=name, dish_slug=slug, options=[],
                combo_components=[], is_voided=False)
    base.update(kw)
    return SimpleNamespace(**base)


class ReleaseMedicineHoldTests(SimpleTestCase):
    def _run(self, item, pk):
        from menu.management.commands.release_scheduled_orders import Command

        tenant = MagicMock()
        tenant.id = 7
        tenant.schema_name = "resto7"
        tenant.slug = "pharma"
        tenant.name = "Pharma"
        tenant.profile = MagicMock()
        tenant.profile.auto_accept_orders = True
        tenant.profile.platform_delivery_enabled = True
        tenant.profile.whatsapp = ""
        tenant.profile.phone = ""
        tenant.profile.address = "1 Ave"
        tenant.profile.business_type = "pharmacy"
        tenant.profile.delivery_zone_id = None

        order = MagicMock()
        order.pk = pk
        order.order_number = f"ORD-H43-{pk}"
        order.scheduled_for = timezone.now()
        order.status = "scheduled"
        order.fulfillment_type = "delivery"
        order.customer_name = "A"
        order.total = Decimal("50")
        order.currency = "MAD"
        order.delivery_address = "2 Ave"
        order.delivery_lat = 35.71
        order.delivery_lng = -5.81
        order.delivery_fee = Decimal("15")
        order.tip_amount = Decimal("0")
        order.delivery_quarter = ""
        order.delivery_landmark = ""
        order.delivery_floor = ""
        order.delivery_instructions = ""
        order.items.all.return_value = [item]

        due_qs = MagicMock()
        due_qs.order_by.return_value.__getitem__.return_value = [order]
        held_qs = MagicMock()
        held_qs.order_by.return_value.__getitem__.return_value = []
        claim_qs = MagicMock()
        claim_qs.update.return_value = 1

        def _filter(*args, **kwargs):
            if "pk" in kwargs:
                return claim_qs
            if "scheduled_for__lt" in kwargs:
                return held_qs
            return due_qs

        with patch(
                "menu.management.commands.release_scheduled_orders.Tenant"
        ) as TenantM, \
                patch("menu.models.Order") as OrderM, \
                patch(
                    "menu.management.commands.release_scheduled_orders"
                    ".schema_context",
                    side_effect=lambda *a, **k: contextlib.nullcontext()), \
                patch("menu.views._placement_eta_minutes", return_value=25), \
                patch("menu.views._delivery_job_ready_minutes",
                      return_value=25), \
                patch("menu.views._broadcast_order_change"), \
                patch("menu.push.push_new_order"), \
                patch("menu.order_service.decrement_deferred_stock",
                      return_value=False) as dec_mock, \
                patch("accounts.wallet_service"
                      ".capture_marketplace_commission") as cap_mock, \
                patch("accounts.delivery_service.tenant_is_p1",
                      return_value=False), \
                patch("accounts.models.DeliveryJob") as DJ, \
                patch("tenancy.delivery_pricing.split_delivery_fee",
                      return_value={
                          "driver_payout": Decimal("10"),
                          "platform_commission": Decimal("0"),
                          "commission_pct": Decimal("0")}), \
                patch("accounts.dispatch.start_dispatch") as sd_mock, \
                patch("accounts.delivery_service"
                      ".set_delivery_job_food_ready"), \
                patch("accounts.tasks.enqueue") as enqueue_mock, \
                patch("accounts.notifications.record_notification"):
            TenantM.LifecycleStatus.ACTIVE = "active"
            (TenantM.objects.filter.return_value.exclude.return_value
             .select_related.return_value) = [tenant]
            OrderM.Status.SCHEDULED = "scheduled"
            OrderM.Status.PENDING = "pending"
            OrderM.Status.CONFIRMED = "confirmed"
            OrderM.FulfillmentType.DELIVERY = "delivery"
            OrderM.objects.filter.side_effect = _filter
            DJ.Status.SEARCHING = "searching"
            DJ.Status.FAILED = "failed"
            DJ.Status.CANCELLED = "cancelled"
            cmd = Command()
            cmd.stdout = MagicMock()
            cmd.style = MagicMock()
            cmd.handle(dry_run=False)
            return {
                "order": order, "claim": claim_qs, "dispatch": sd_mock,
                "enqueue": enqueue_mock, "dec": dec_mock, "cap": cap_mock,
                "dj_create": DJ.objects.create,
            }

    def test_scheduled_medicine_order_held_not_released(self):
        out = self._run(_item(name="Doliprane 1000"), pk=4301)
        out["claim"].update.assert_not_called()
        out["dispatch"].assert_not_called()
        out["dj_create"].assert_not_called()
        out["dec"].assert_not_called()
        out["cap"].assert_not_called()
        self.assertEqual(out["order"].status, "scheduled")
        # Owner alerted about the hold (throttled push enqueue).
        self.assertTrue(out["enqueue"].called)

    def test_scheduled_parapharmacy_order_releases(self):
        out = self._run(_item(), pk=4302)
        out["claim"].update.assert_called_once()
        self.assertEqual(
            out["claim"].update.call_args[1]["status"], "confirmed")
        out["dispatch"].assert_called_once()


def _make_driver(pk=1):
    from accounts.models import Customer
    c = Customer(
        id=pk, name="Rider", phone="+212600000009",
        driver_vehicle_type="motorbike",
        driver_verification_status="approved",
        is_driver=True, driver_approved=True, is_driver_online=True,
        driver_vehicle="",
        driver_id_doc_url="https://x/id.jpg",
        driver_licence_url="https://x/lic.jpg",
        driver_insurance_url="https://x/ins.jpg",
        driver_registration_url="https://x/reg.jpg",
    )
    c.driver_position_updated_at = timezone.now()
    c.driver_lat = 35.71
    c.driver_lng = -5.81
    c.save = MagicMock()
    return c


class DriverAcceptMedicineTests(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        from accounts.views import DriverJobAcceptView
        self.view = DriverJobAcceptView.as_view()
        for target, kw in [
                ("accounts.delivery_scale.active_jobs_for",
                 {"return_value": []}),
                ("accounts.cash_service.driver_at_cash_cap",
                 {"return_value": False}),
                ("accounts.cash_service.driver_cod_blocked",
                 {"return_value": (False, "", {})}),
                ("accounts.delivery_scale.dispatch_eligibility",
                 {"return_value": (True, "", {})}),
                ("accounts.views._read_admin_order_status",
                 {"return_value": "confirmed"})]:
            p = patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        rr = patch("accounts.models.RideRequest")
        self.MockRR = rr.start()
        self.addCleanup(rr.stop)
        self.MockRR.objects.filter.return_value.exclude.return_value \
            .exists.return_value = False

    def _accept(self, block_reason):
        customer = _make_driver()
        job = MagicMock()
        job.id = 9
        job.pk = 9
        job.status = "searching"
        job.driver = None
        job.driver_id = None
        job.tenant_id = 1
        job.order_number = "ORD-001"
        job.is_open_pool = True
        job.offered_to_id = None
        job.offer_expires_at = None
        job.declined_by = []
        job.business_type = "pharmacy"
        job.released_by_driver_id = None
        job.release_exclusion_until = None
        job.save = MagicMock()
        with patch("accounts.models.DeliveryJob") as mock_dj, \
                patch("accounts.models.Customer.objects") as mock_cust, \
                patch("accounts.views._serialize_driver_active_job",
                      return_value={"id": 9, "status": "assigned"}), \
                patch("accounts.views._notify_customer_milestone"), \
                patch("accounts.dispatch.order_medicine_block_reason",
                      return_value=block_reason, create=True), \
                patch("django.db.transaction.atomic") as mock_atomic:
            mock_atomic.return_value.__enter__ = lambda s: None
            mock_atomic.return_value.__exit__ = lambda s, *a: None
            mock_dj.Status.SEARCHING = "searching"
            mock_dj.Status.ASSIGNED = "assigned"
            mock_dj.Status.AT_RESTAURANT = "at_restaurant"
            mock_dj.Status.PICKED_UP = "picked_up"
            mock_dj.Status.FAILED = "failed"
            mock_dj.Status.CANCELLED = "cancelled"
            mock_dj.ACTIVE_STATUSES = ("assigned", "at_restaurant",
                                       "picked_up")
            mock_dj.objects.filter.return_value.first.return_value = None
            mock_dj.objects.filter.return_value.exclude.return_value \
                .first.return_value = None
            mock_dj.objects.select_for_update.return_value.get \
                .return_value = job
            mock_cust.select_for_update.return_value.filter.return_value \
                .first.return_value = customer
            req = self.factory.post("/api/driver/jobs/9/accept/")
            req.session = {}
            force_authenticate(req, user=customer)
            resp = self.view(req, job_id=9)
        return resp, job, customer

    def test_medicine_order_accept_refused(self):
        resp, job, _customer = self._accept("medicine_not_sold_online")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.data.get("code"),
                         "medicine_not_sold_online")
        self.assertIsNone(job.driver)
        self.assertEqual(job.status, "searching")
        job.save.assert_not_called()

    def test_clean_order_accept_still_works(self):
        resp, job, customer = self._accept(None)
        self.assertEqual(resp.status_code, 200)
        self.assertIs(job.driver, customer)


class VariantModerationTests(SimpleTestCase):
    def _dish(self):
        from decimal import Decimal as D
        from menu.models import (Category, Dish, DishOption, OptionGroup,
                                 SuperCategory)
        sc = SuperCategory(id=1, name="Care", slug="care")
        cat = Category(id=2, name="Hygiene", slug="hygiene",
                       super_category=sc)
        dish = Dish(id=3, category=cat, name="Boite 30", slug="boite-30",
                    price=D("40.00"))
        med = DishOption(id=11, dish=dish, name="Doliprane 1000",
                         price_delta=D("0"), price_absolute=D("25.00"))
        clean = DishOption(id=12, dish=dish, name="Tube 200ml",
                           price_delta=D("0"), price_absolute=D("30.00"))
        group = OptionGroup(id=21, dish=dish, name="Format",
                            min_select=0, max_select=1)
        gmed = DishOption(id=13, dish=dish, group=group,
                          name="Paracetamol 500", price_delta=D("5.00"))
        gclean = DishOption(id=14, dish=dish, group=group,
                            name="Pack 12", price_delta=D("2.00"))
        dish._prefetched_objects_cache = {
            "options": [med, clean],
            "option_groups": [group],
            "combo_components": [],
        }
        group._prefetched_objects_cache = {"options": [gmed, gclean]}
        return dish

    def test_public_catalogue_hides_medicine_variants(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(self._dish(), context={}).data
        names = [o["name"] for o in data["options"]]
        self.assertEqual(names, ["Tube 200ml"])
        gnames = [o["name"] for g in data["option_groups"]
                  for o in g["options"]]
        self.assertEqual(gnames, ["Pack 12"])

    def test_owner_preview_keeps_medicine_variants(self):
        from menu.serializers import DishSerializer
        data = DishSerializer(
            self._dish(), context={"can_preview": True}).data
        names = [o["name"] for o in data["options"]]
        self.assertIn("Doliprane 1000", names)
        gnames = [o["name"] for g in data["option_groups"]
                  for o in g["options"]]
        self.assertIn("Paracetamol 500", gnames)
