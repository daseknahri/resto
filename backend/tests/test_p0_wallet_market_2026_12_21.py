"""P0-1 + P0-2 proof tests (21 Dec 2026, gap-next selling-ordering 1-2).

P0-1: shared wallet requires BOTH SHARED_WALLET_ENABLED and
WALLET_REAL_MONEY_ENABLED everywhere (counter top-up, reversal, owner
payout, journal refund/payment, entitlements); deploy check refuses
shared-on/real-off. Legacy refund (money exit) still moves with NO
journal legs in that state.

P0-2: marketplace order/menu/directory gate on the effective product
(tenant plan-or-flag, most restrictive wins), not the flag alone;
heal command dry-run reports flag/plan desync for all tenants.

Wallet real money stays OFF in production; tests flip flags explicitly.
"""
from contextlib import contextmanager
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate


def _tenant(slug, plan_code):
    from tenancy.models import Plan, Tenant
    plan, _ = Plan.objects.get_or_create(
        code=plan_code, defaults={"name": plan_code.title()})
    t = Tenant(schema_name=slug, name=slug.title(), slug=slug, plan=plan)
    t.auto_create_schema = False
    t.save()
    return t


def _customer(phone, **kw):
    from accounts.models import Customer
    return Customer.objects.create(phone=phone, phone_verified=True, **kw)


# ---------------------------------------------------------------- P0-1

# NOTE: method-level override_settings -- the suite conftest autouse
# fixture forces WALLET_REAL_MONEY_ENABLED=True and would clobber a
# class-level decorator.
class SharedWalletLicenceGateTests(TransactionTestCase):
    """Shared ON + real-money OFF: every shared-wallet money path refuses."""

    def setUp(self):
        self.tenant = _tenant("p0gate", "growth")
        self.cust = _customer("+212600000201", wallet_balance=Decimal("100.00"))

    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_enabled_requires_both_flags(self):
        from accounts import shared_wallet as sw
        self.assertTrue(sw.shared_flag_enabled())
        self.assertFalse(sw.enabled())
        self.assertEqual(sw.disabled_code(), "wallet_real_money_disabled")
        with self.settings(SHARED_WALLET_ENABLED=False,
                           WALLET_REAL_MONEY_ENABLED=True):
            self.assertFalse(sw.enabled())
            self.assertEqual(sw.disabled_code(), "shared_wallet_disabled")
        with self.settings(SHARED_WALLET_ENABLED=True,
                           WALLET_REAL_MONEY_ENABLED=True):
            self.assertTrue(sw.enabled())

    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_all_money_paths_refuse_and_write_nothing(self):
        from accounts import shared_wallet as sw
        from accounts.models import OwnerSettlementPayout, SharedWalletEntry
        from accounts.wallet_service import WalletRealMoneyDisabled

        calls = [
            lambda: sw.counter_topup(
                tenant_id=self.tenant.id, customer_id=self.cust.id,
                amount="50.00", idempotency_key="p0-topup"),
            lambda: sw.reverse_counter_topup(
                tenant_id=self.tenant.id, customer_id=self.cust.id,
                amount="50.00", idempotency_key="p0-rev",
                original_group_key="p0-topup"),
            lambda: sw.record_owner_payout(
                tenant_id=self.tenant.id, amount="50.00",
                idempotency_key="p0-payout"),
            lambda: sw.post_order_payment(
                tenant_id=self.tenant.id, customer_id=self.cust.id,
                amount="50.00", group_key="p0-pay"),
            lambda: sw.post_refund(
                tenant_id=self.tenant.id, customer_id=self.cust.id,
                amount="50.00", group_key="p0-refund"),
        ]
        for call in calls:
            with self.assertRaises(WalletRealMoneyDisabled) as ctx:
                call()
            self.assertEqual(ctx.exception.code, "wallet_real_money_disabled")
        self.assertEqual(SharedWalletEntry.objects.count(), 0)
        self.assertEqual(OwnerSettlementPayout.objects.count(), 0)
        self.cust.refresh_from_db()
        self.assertEqual(self.cust.wallet_balance, Decimal("100.00"))

    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_legacy_refund_still_exits_without_journal(self):
        # Money already held must be able to exit while real money is
        # off; the shared journal simply posts nothing.
        from accounts.models import SharedWalletEntry
        from accounts.wallet_service import credit_wallet
        credit_wallet(self.cust.id, Decimal("30.00"), tx_type="refund",
                      idempotency_key="p0-legacy-refund",
                      tenant_id=self.tenant.id, reference="order:p0")
        self.cust.refresh_from_db()
        self.assertEqual(self.cust.wallet_balance, Decimal("130.00"))
        self.assertEqual(SharedWalletEntry.objects.count(), 0)

    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_entitlements_hide_shared_wallet(self):
        from tenancy.models import Plan
        from tenancy.tiering import plan_entitlements
        ents = plan_entitlements(Plan(code="growth"))
        self.assertFalse(ents["shared_wallet_enabled"])
        with self.settings(WALLET_REAL_MONEY_ENABLED=True):
            ents = plan_entitlements(Plan(code="growth"))
            self.assertTrue(ents["shared_wallet_enabled"])
            # P1 never advertises it, even with both flags on.
            ents = plan_entitlements(Plan(code="starter"))
            self.assertFalse(ents["shared_wallet_enabled"])

    @override_settings(SHARED_WALLET_ENABLED=False, WALLET_REAL_MONEY_ENABLED=False)
    def test_shared_get_exposes_real_money_flag_for_ui_gating(self):
        from accounts.models import User
        from menu.views import OwnerSharedWalletView
        admin = User.objects.create(username="p0getflag", is_superuser=True)
        req = APIRequestFactory().get("/api/owner/wallet/shared/")
        force_authenticate(req, user=admin)
        req.tenant = SimpleNamespace(id=self.tenant.id, schema_name="p0gate")
        resp = OwnerSharedWalletView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.data["enabled"])
        self.assertFalse(resp.data["wallet_real_money_enabled"])

    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_admin_payout_view_403_wallet_real_money_disabled(self):
        from accounts.models import User
        from accounts.views import AdminSharedWalletSettlementView
        admin = User.objects.create(username="p0admin", is_superuser=True)
        req = APIRequestFactory().post(
            "/api/admin/shared-wallet-settlement/",
            {"tenant_id": self.tenant.id, "amount": "10.00",
             "idempotency_key": "p0-view-payout"}, format="json")
        force_authenticate(req, user=admin)
        resp = AdminSharedWalletSettlementView.as_view()(req)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "wallet_real_money_disabled")


    @override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=False)
    def test_owner_topup_and_reverse_views_403_wallet_real_money_disabled(self):
        from accounts.models import User
        from menu.views import OwnerSharedWalletReverseView, OwnerSharedWalletView
        admin = User.objects.create(username="p0owner", is_superuser=True)
        tenant_ns = SimpleNamespace(id=self.tenant.id, schema_name="p0gate")
        for view_cls, data in [
            (OwnerSharedWalletView,
             {"customer_id": self.cust.id, "amount": "10.00",
              "idempotency_key": "p0-view-topup"}),
            (OwnerSharedWalletReverseView,
             {"customer_id": self.cust.id, "amount": "10.00",
              "topup_group_key": "p0-view-topup",
              "idempotency_key": "p0-view-rev"}),
        ]:
            req = APIRequestFactory().post("/api/owner/wallet/shared/",
                                          data, format="json")
            force_authenticate(req, user=admin)
            req.tenant = tenant_ns
            resp = view_cls.as_view()(req)
            self.assertEqual(resp.status_code, 403)
            self.assertEqual(resp.data["code"], "wallet_real_money_disabled")


@override_settings(SHARED_WALLET_ENABLED=True, WALLET_REAL_MONEY_ENABLED=True)
class SharedWalletBothFlagsTests(TransactionTestCase):
    def test_both_on_topup_journal_payout_reverse_work(self):
        from accounts import shared_wallet as sw
        tenant = _tenant("p0both", "growth")
        cust = _customer("+212600000202")
        sw.counter_topup(tenant_id=tenant.id, customer_id=cust.id,
                         amount="200.00", idempotency_key="p0b-topup")
        sw.post_order_payment(tenant_id=tenant.id, customer_id=cust.id,
                              amount="80.00", group_key="p0b-pay")
        self.assertEqual(sw.owner_settlement_balance(tenant.id),
                         Decimal("-120.00"))
        sw.post_refund(tenant_id=tenant.id, customer_id=cust.id,
                       amount="30.00", group_key="p0b-refund")
        self.assertEqual(sw.owner_settlement_balance(tenant.id),
                         Decimal("-150.00"))
        sw.reverse_counter_topup(
            tenant_id=tenant.id, customer_id=cust.id, amount="50.00",
            idempotency_key="p0b-rev", original_group_key="p0b-topup")
        # Payout needs a positive settlement: order payment at a second
        # tenant, then pay that owner out.
        other = _tenant("p0both2", "pro")
        sw.post_order_payment(tenant_id=other.id, customer_id=cust.id,
                              amount="40.00", group_key="p0b-pay2")
        payout, balance = sw.record_owner_payout(
            tenant_id=other.id, amount="40.00", idempotency_key="p0b-payout")
        self.assertEqual(balance, Decimal("0.00"))
        self.assertTrue(sw.ledger_integrity()["balanced"])


class SharedWalletDeployCheckTests(SimpleTestCase):
    def test_shared_on_real_off_is_deploy_error(self):
        from config.checks import shared_wallet_requires_real_money_licence
        with self.settings(SHARED_WALLET_ENABLED=True,
                           WALLET_REAL_MONEY_ENABLED=False, DEBUG=False):
            issues = shared_wallet_requires_real_money_licence(None)
        self.assertEqual([i.id for i in issues], ["kepoli.E004"])
        with self.settings(SHARED_WALLET_ENABLED=True,
                           WALLET_REAL_MONEY_ENABLED=True, DEBUG=False):
            self.assertEqual(shared_wallet_requires_real_money_licence(None), [])
        with self.settings(SHARED_WALLET_ENABLED=False,
                           WALLET_REAL_MONEY_ENABLED=False, DEBUG=False):
            self.assertEqual(shared_wallet_requires_real_money_licence(None), [])


# ---------------------------------------------------------------- P0-2

class MarketplaceProductCodeTests(SimpleTestCase):
    def _code(self, plan_code, flag):
        from tenancy.menu_only import marketplace_product_code
        tenant = SimpleNamespace(plan=SimpleNamespace(code=plan_code))
        profile = SimpleNamespace(menu_only_mode=flag)
        return marketplace_product_code(tenant, profile)

    def test_most_restrictive_of_plan_or_flag_wins(self):
        # Starter plan + desynced flag False: still P1 (the P0-2 hole).
        self.assertEqual(self._code("starter", False), "menu_whatsapp")
        self.assertEqual(self._code("basic", False), "menu_whatsapp")
        # Growth/pro + desynced flag True: P1 until healed.
        self.assertEqual(self._code("growth", True), "menu_whatsapp")
        self.assertEqual(self._code("pro", True), "menu_whatsapp")
        # In-sync P2/P3 pass; unknown plan fails closed.
        self.assertEqual(self._code("growth", False), "online_ordering")
        self.assertEqual(self._code("pro", False), "full_pos")
        self.assertEqual(self._code("typo-plan", False), "menu_whatsapp")


class _FakeDNE(Exception):
    pass


@contextmanager
def _sc_noop(*args, **kwargs):
    yield


def _mock_tenant_profile(plan_code, flag):
    tenant = MagicMock()
    tenant.slug = "p0shop"
    tenant.name = "P0 Shop"
    tenant.schema_name = "p0shop"
    tenant.plan.code = plan_code
    profile = MagicMock()
    profile.is_menu_published = True
    profile.menu_only_mode = flag
    profile_cls = MagicMock()
    profile_cls.objects.filter.return_value.first.return_value = profile
    return tenant, profile_cls


class MarketplaceMenuOrderGateTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.factory = APIRequestFactory()

    def _menu_resp(self, plan_code, flag):
        from accounts.views import MarketplaceMenuView
        tenant, profile_cls = _mock_tenant_profile(plan_code, flag)
        req = self.factory.get("/api/marketplace/menu/p0shop/")
        req.session = {}
        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_noop), \
                    patch("tenancy.models.Profile", profile_cls):
                return MarketplaceMenuView.as_view()(req, slug="p0shop")

    def _order_resp(self, plan_code, flag):
        from accounts.views import MarketplacePlaceOrderView
        tenant, profile_cls = _mock_tenant_profile(plan_code, flag)
        req = self.factory.post(
            "/api/marketplace/order/",
            {"restaurant": "p0shop", "items": [{"slug": "x", "qty": 1}],
             "fulfillment_type": "pickup"}, format="json")
        req.session = {}
        anon = MagicMock()
        anon.is_authenticated = False
        req.user = anon
        with patch("tenancy.models.Tenant") as mock_tenant:
            mock_tenant.DoesNotExist = _FakeDNE
            tenant.lifecycle_status = mock_tenant.LifecycleStatus.ACTIVE
            mock_tenant.objects.get.return_value = tenant
            with patch("django_tenants.utils.schema_context", _sc_noop), \
                    patch("tenancy.models.Profile", profile_cls):
                return MarketplacePlaceOrderView.as_view()(req)

    def test_starter_plan_flag_false_menu_and_order_refused(self):
        resp = self._menu_resp("starter", False)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.data["code"], "unavailable")
        resp = self._order_resp("starter", False)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "menu_only_mode")

    def test_growth_plan_flag_true_menu_and_order_refused_until_healed(self):
        resp = self._menu_resp("growth", True)
        self.assertEqual(resp.status_code, 404)
        resp = self._order_resp("growth", True)
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.data["code"], "menu_only_mode")


class MarketplaceDirectoryGateTests(TransactionTestCase):
    def test_directory_lists_only_effective_p2_p3(self):
        from accounts.views import MarketplaceView
        from tenancy.models import Profile
        cache.clear()
        cases = [
            ("p0dir-starter-desync", "starter", False),   # must NOT list
            ("p0dir-growth-desync", "growth", True),      # must NOT list
            ("p0dir-growth", "growth", False),            # lists
            ("p0dir-pro", "pro", False),                  # lists
            ("p0dir-starter", "starter", True),           # must NOT list
        ]
        for slug, plan_code, flag in cases:
            tenant = _tenant(slug, plan_code)
            Profile.objects.create(
                tenant=tenant, directory_opt_in=True,
                is_menu_published=True, menu_only_mode=flag)
        req = APIRequestFactory().get("/api/marketplace/")
        resp = MarketplaceView.as_view()(req)
        self.assertEqual(resp.status_code, 200)
        slugs = {r["slug"] for r in resp.data["restaurants"]}
        self.assertIn("p0dir-growth", slugs)
        self.assertIn("p0dir-pro", slugs)
        self.assertNotIn("p0dir-starter-desync", slugs)
        self.assertNotIn("p0dir-growth-desync", slugs)
        self.assertNotIn("p0dir-starter", slugs)


class HealDesyncReportTests(TransactionTestCase):
    def test_desync_reported_in_dry_run_and_not_healed(self):
        from tenancy.models import Profile
        starter = _tenant("p0heal-starter", "starter")
        Profile.objects.create(tenant=starter, menu_only_mode=False)
        growth = _tenant("p0heal-growth", "growth")
        Profile.objects.create(tenant=growth, menu_only_mode=True)
        ok = _tenant("p0heal-ok", "growth")
        Profile.objects.create(tenant=ok, menu_only_mode=False)

        from sales.management.commands.heal_open_ended_subscriptions import (
            menu_only_flag_desyncs,
        )
        rows = {t.slug: (plan, actual, expected)
                for t, plan, actual, expected in menu_only_flag_desyncs()}
        self.assertEqual(rows["p0heal-starter"], ("starter", False, True))
        self.assertEqual(rows["p0heal-growth"], ("growth", True, False))
        self.assertNotIn("p0heal-ok", rows)

        out = StringIO()
        call_command("heal_open_ended_subscriptions", stdout=out)
        text = out.getvalue()
        self.assertIn("desync tenant=p0heal-starter", text)
        self.assertIn("desync tenant=p0heal-growth", text)
        # Dry-run changed nothing.
        self.assertFalse(Profile.objects.get(tenant=starter).menu_only_mode)
        self.assertTrue(Profile.objects.get(tenant=growth).menu_only_mode)
