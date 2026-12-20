"""Three products + shared wallet + platform drivers (19 Dec 2026 rulings).

P1 menu_whatsapp 99 / P2 online_ordering 149 decided-for-start / P3 full_pos 249.
Shared wallet license-gated OFF by default. Driver signup motorcycle+papers.
"""
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone


def _tenant(slug, plan):
    from tenancy.models import Tenant

    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


class TierMatrixTests(SimpleTestCase):
    def test_products_single_source_of_truth(self):
        from tenancy.tiering import PRODUCTS, canonical_plan_code, product_code_for_plan

        self.assertEqual(PRODUCTS["menu_whatsapp"]["price_monthly_mad"], "99.00")
        self.assertEqual(PRODUCTS["menu_whatsapp"]["price_status"], "decided")
        # P2 price 149 decided-for-start (user ruling 19 Dec 2026).
        self.assertEqual(PRODUCTS["online_ordering"]["price_monthly_mad"], "149.00")
        self.assertEqual(PRODUCTS["online_ordering"]["price_status"], "decided_for_start")
        self.assertEqual(PRODUCTS["full_pos"]["price_monthly_mad"], "249.00")
        self.assertEqual(canonical_plan_code("online_ordering"), "growth")
        self.assertEqual(canonical_plan_code("menu_whatsapp"), "starter")
        self.assertEqual(canonical_plan_code("full_pos"), "pro")
        self.assertEqual(product_code_for_plan("pro", menu_only_mode=True), "menu_whatsapp")
        self.assertEqual(product_code_for_plan("growth"), "online_ordering")
        self.assertFalse(PRODUCTS["menu_whatsapp"]["capabilities"]["wallet"])
        self.assertTrue(PRODUCTS["online_ordering"]["capabilities"]["wallet"])
        self.assertFalse(PRODUCTS["online_ordering"]["capabilities"]["pos"])
        self.assertTrue(PRODUCTS["full_pos"]["capabilities"]["kitchen"])

    def test_product_blocked_matrix(self):
        from tenancy.menu_only import product_blocked

        p1_blocked = [
            "/api/place-order/", "/api/checkout-intent/",
            "/api/owner/orders/3/status/", "/api/owner/reservations/",
            "/api/owner/wallet/shared/", "/api/orders/ABC/pay-wallet/",
            "/api/owner/delivery-zone/", "/api/owner/kitchen/",
            "/api/staff/orders/", "/api/owner/tables/",
        ]
        for path in p1_blocked:
            self.assertTrue(product_blocked(path, "menu_whatsapp", "POST"), path)
        for path in ["/api/order-handoff/", "/api/owner/dishes/", "/api/owner/billing/"]:
            self.assertFalse(product_blocked(path, "menu_whatsapp", "POST"), path)
        # P2: online surfaces open, POS closed.
        for path in ["/api/place-order/", "/api/owner/orders/3/status/",
                     "/api/owner/reservations/", "/api/owner/wallet/shared/",
                     "/api/orders/ABC/pay-wallet/", "/api/owner/delivery-zone/"]:
            self.assertFalse(product_blocked(path, "online_ordering", "POST"), path)
        for path in ["/api/owner/kitchen/", "/api/owner/tables/", "/api/tables/",
                     "/api/staff/orders/", "/api/waiter-call/", "/api/owner/z-report/",
                     "/api/owner/drawer/", "/api/owner/dishes/3/recipe/"]:
            self.assertTrue(product_blocked(path, "online_ordering", "POST"), path)
        self.assertFalse(product_blocked("/api/staff/change-password/", "online_ordering", "POST"))
        for path in p1_blocked:
            self.assertFalse(product_blocked(path, "full_pos", "POST"), path)

    def test_profile_capabilities_by_product_and_business_type(self):
        from tenancy.models import Profile

        p1 = Profile(menu_only_mode=True, business_type="restaurant").capabilities
        self.assertFalse(any(p1.values()))
        from tenancy.models import Plan, Tenant
        p2_profile = Profile(menu_only_mode=False, business_type="restaurant",
                             tenant=Tenant(plan=Plan(code="growth")))
        p2 = p2_profile.capabilities
        self.assertTrue(p2["reservations"])
        self.assertFalse(p2["tables"] or p2["waiter"] or p2["kitchen"])
        shop = Profile(menu_only_mode=False, business_type="grocery",
                       tenant=Tenant(plan=Plan(code="growth")))
        self.assertFalse(shop.capabilities["reservations"])

    def test_signup_plans_include_p2(self):
        from sales.billing_views import SIGNUP_PLANS

        for code in ("basic", "menu_whatsapp", "growth", "online_ordering", "pro", "full_pos"):
            self.assertIn(code, SIGNUP_PLANS)


@override_settings(SHARED_WALLET_ENABLED=True)
class SharedWalletDbTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer
        from tenancy.models import Plan, Profile

        self.starter = Plan.objects.get_or_create(code="starter", defaults={"name": "Basic", "price_monthly": Decimal("99")})[0]
        self.growth = Plan.objects.get_or_create(code="growth", defaults={"name": "Online ordering", "price_monthly": Decimal("149")})[0]
        self.pro = Plan.objects.get_or_create(code="pro", defaults={"name": "Pro", "price_monthly": Decimal("249")})[0]
        self.a = _tenant("wallet-a", self.growth)
        self.b = _tenant("wallet-b", self.pro)
        self.p1 = _tenant("wallet-p1", self.starter)
        Profile.objects.create(tenant=self.a, business_type="grocery")
        Profile.objects.create(tenant=self.b, business_type="restaurant")
        Profile.objects.create(tenant=self.p1, business_type="restaurant", menu_only_mode=True)
        self.customer = Customer.objects.create(
            name="Client", phone="+212600000001", phone_verified=True)

    def test_counter_topup_spend_cross_restaurant_refund_payout(self):
        from accounts import shared_wallet as sw
        from accounts.models import Customer, SharedWalletEntry
        from accounts.wallet_service import credit_wallet, debit_wallet

        sw.counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                         amount="200.00", idempotency_key="topup-1", reference="cash")
        # Idempotent replay does not double-credit.
        sw.counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                         amount="200.00", idempotency_key="topup-1", reference="cash")
        self.assertEqual(Customer.objects.get(pk=self.customer.id).wallet_balance, Decimal("200.00"))
        self.assertEqual(sw.owner_settlement_balance(self.a.id), Decimal("-200.00"))

        # Spend at a different business (shared across restaurants).
        debit_wallet(self.customer.id, Decimal("80.00"), idempotency_key="order-b-1",
                     tenant_id=self.b.id, reference="order-b")
        self.assertEqual(Customer.objects.get(pk=self.customer.id).wallet_balance, Decimal("120.00"))
        self.assertEqual(sw.owner_settlement_balance(self.b.id), Decimal("80.00"))

        # Refund reverses B's settlement.
        credit_wallet(self.customer.id, Decimal("30.00"), tx_type="refund",
                      idempotency_key="refund-b-1", tenant_id=self.b.id, reference="order-b")
        self.assertEqual(sw.owner_settlement_balance(self.b.id), Decimal("50.00"))

        # Payout cannot exceed owed; exact payout settles and is idempotent.
        from accounts.wallet_service import WalletError
        with self.assertRaises(WalletError):
            sw.record_owner_payout(tenant_id=self.b.id, amount="60.00", idempotency_key="pay-1")
        payout, balance = sw.record_owner_payout(
            tenant_id=self.b.id, amount="50.00", idempotency_key="pay-2", method="cash")
        self.assertEqual(balance, Decimal("0.00"))
        again, _ = sw.record_owner_payout(
            tenant_id=self.b.id, amount="50.00", idempotency_key="pay-2", method="cash")
        self.assertEqual(again.id, payout.id)

        # Reversal of remaining counter top-up balance portion.
        sw.reverse_counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                                 amount="20.00", idempotency_key="rev-1")
        self.assertEqual(sw.owner_settlement_balance(self.a.id), Decimal("-180.00"))
        self.assertTrue(sw.ledger_integrity()["balanced"])
        for group in SharedWalletEntry.objects.values_list("group_key", flat=True).distinct():
            total = sum(e.signed_amount for e in SharedWalletEntry.objects.filter(group_key=group))
            self.assertEqual(total, Decimal("0.00"), group)

    def test_p1_refused_and_caps(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError

        with self.assertRaises(WalletError):
            sw.counter_topup(tenant_id=self.p1.id, customer_id=self.customer.id,
                             amount="50.00", idempotency_key="p1-topup")
        with self.assertRaises(WalletError):  # below minimum
            sw.counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                             amount="5.00", idempotency_key="small")
        with self.assertRaises(WalletError):  # above per-topup maximum
            sw.counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                             amount="3000.00", idempotency_key="big")

    @override_settings(SHARED_WALLET_ENABLED=False)
    def test_license_gate_off_refuses(self):
        from accounts import shared_wallet as sw
        from accounts.wallet_service import WalletError

        self.assertFalse(sw.enabled())
        with self.assertRaises(WalletError):
            sw.counter_topup(tenant_id=self.a.id, customer_id=self.customer.id,
                             amount="50.00", idempotency_key="gated")


class UpgradePathDbTests(TransactionTestCase):
    def setUp(self):
        from tenancy.models import Plan, Profile

        self.starter = Plan.objects.get_or_create(code="starter", defaults={"name": "Basic", "price_monthly": Decimal("99")})[0]
        self.growth = Plan.objects.get_or_create(code="growth", defaults={"name": "Online ordering", "price_monthly": Decimal("149")})[0]
        self.pro = Plan.objects.get_or_create(code="pro", defaults={"name": "Pro", "price_monthly": Decimal("249")})[0]
        self.tenant = _tenant("upgrade-shop", self.starter)
        Profile.objects.create(tenant=self.tenant, business_type="retail", menu_only_mode=True)

    def test_p1_to_p2_request_then_prorated_approval(self):
        from sales.services import create_tier_upgrade_request, decide_tier_upgrade_request
        from tenancy.models import Profile, Tenant

        req = create_tier_upgrade_request(
            tenant=self.tenant, requester=None, target_plan_code="online_ordering")
        self.assertEqual(req.target_plan.code, "growth")
        # No subscription period on record: full monthly difference
        # (149 - 99 = 50 MAD) must be recorded before approval.
        with self.assertRaisesMessage(ValueError, "50.00 MAD"):
            decide_tier_upgrade_request(request_id=req.id, decision="approve", actor=None)
        req.refresh_from_db()
        self.assertEqual(req.status, "pending")
        decide_tier_upgrade_request(
            request_id=req.id, decision="approve", actor=None, invoice_amount="50.00")
        req.refresh_from_db()
        self.assertEqual(req.status, "approved")
        self.assertEqual(Tenant.objects.get(pk=self.tenant.pk).plan.code, "growth")
        self.assertFalse(Profile.objects.get(tenant=self.tenant).menu_only_mode)

    def test_downgrade_refused(self):
        from sales.services import create_tier_upgrade_request
        from tenancy.models import Tenant

        Tenant.objects.filter(pk=self.tenant.id).update(plan=self.growth)
        from tenancy.models import Profile
        Profile.objects.filter(tenant=self.tenant).update(menu_only_mode=False)
        self.tenant.refresh_from_db()
        with self.assertRaises(ValueError):
            create_tier_upgrade_request(
                tenant=self.tenant, requester=None, target_plan_code="basic")


class PlatformDriverDbTests(TransactionTestCase):
    def setUp(self):
        from accounts.models import Customer

        self.driver = Customer.objects.create(
            name="Rider One", phone="+212600000002", phone_verified=True,
            is_driver=True, driver_approved=True, is_driver_online=True,
            driver_verification_status="approved",
            driver_lat=Decimal("35.76"), driver_lng=Decimal("-5.83"),
            driver_position_updated_at=timezone.now())

    def test_only_approved_online_not_suspended_offered(self):
        from accounts.dispatch import pick_nearest_driver
        from accounts.models import Customer

        job = SimpleNamespace(pickup_lat=35.76, pickup_lng=-5.83)
        picked = pick_nearest_driver(job, [])
        self.assertIsNotNone(picked)
        self.assertEqual(picked.id, self.driver.id)

        Customer.objects.filter(pk=self.driver.id).update(
            driver_verification_status="suspended")
        self.assertIsNone(pick_nearest_driver(job, []))

        Customer.objects.filter(pk=self.driver.id).update(
            driver_verification_status="approved", is_driver_online=False)
        self.assertIsNone(pick_nearest_driver(job, []))

    def test_papers_state_booleans_only(self):
        from accounts.views import _driver_papers_state

        state = _driver_papers_state(SimpleNamespace(
            driver_id_doc_url="https://private/id.jpg", driver_licence_url="",
            driver_insurance_url="https://private/ins.jpg", driver_registration_url=""))
        self.assertEqual(state, {"id": True, "licence": False,
                                 "insurance": True, "registration": False})
